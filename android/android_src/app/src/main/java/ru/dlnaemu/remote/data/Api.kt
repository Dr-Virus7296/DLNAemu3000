package ru.dlnaemu.remote.data

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Response
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.sse.EventSource
import okhttp3.sse.EventSourceListener
import okhttp3.sse.EventSources
import org.json.JSONObject
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

/** HTTP-клиент к эндпоинтам /app/v1/… сервера dlna-emu. Все вызовы блокирующие — звать из Dispatchers.IO. */
class Api(baseUrl: String, private val token: String) {
    val base: String = normalizeBase(baseUrl)

    private val http = OkHttpClient.Builder()
        .connectTimeout(4, TimeUnit.SECONDS)
        .readTimeout(40, TimeUnit.SECONDS)      // запуск трека на ресивере идёт через его меню — до нескольких секунд
        .writeTimeout(10, TimeUnit.SECONDS)
        .build()

    // сервер шлёт «: ping» каждые 12 с; 45 с тишины = обрыв (Wi-Fi ушёл, сервер перезапущен)
    private val sseHttp = http.newBuilder()
        .readTimeout(45, TimeUnit.SECONDS)
        .retryOnConnectionFailure(false)
        .build()

    /** Вкладка ресивера: ко всем запросам /app/v1/… добавляется ?rx=<марка> — сервер отвечает за этот ресивер. */
    @Volatile var rx: String = ""

    private fun withRx(path: String): String {
        val r = rx
        if (r.isBlank() || !path.startsWith("/app/v1/") || path.contains("rx=")) return path
        return path + (if (path.contains('?')) "&" else "?") + "rx=" + URLEncoder.encode(r, "UTF-8")
    }

    private fun req(path: String): Request.Builder {
        val b = Request.Builder().url(base + withRx(path))
        if (token.isNotBlank()) b.header("Authorization", "Bearer $token")
        return b
    }

    // файл трека: сервер сначала открывает поток площадки, поэтому ждём ответа заметно дольше обычного
    private val fileHttp = http.newBuilder()
        .readTimeout(180, TimeUnit.SECONDS)
        .build()

    fun get(path: String): JSONObject = exec(req(path).get().build())

    /** Скачать файл /app/v1/…: ответ отдаём блоку как есть (тело читать внутри него). */
    fun <T> fetch(path: String, block: (Response) -> T): T =
        fileHttp.newCall(req(path).get().build()).execute().use { block(it) }

    /**
     * Адрес обложки, который приложению точно доступен. Обложки сервера лежат на DLNA-порту по адресу, который сервер
     * определил сам (у роутера с несколькими интерфейсами он бывает «не тот»), поэтому берём их через порт API —
     * тот же адрес, по которому приложение уже работает. Обложки из интернета (https, CDN площадок) не трогаем.
     */
    fun coverUrl(raw: String): String {
        if (raw.isBlank()) return ""
        val pathStart = when {
            raw.startsWith("/") -> 0
            raw.startsWith("http://") -> raw.indexOf('/', 7)
            else -> -1
        }
        if (pathStart < 0 || !raw.startsWith("/cover/", pathStart)) return raw
        val p = URLEncoder.encode(raw.substring(pathStart), "UTF-8")
        val tk = if (token.isNotBlank()) "&token=" + URLEncoder.encode(token, "UTF-8") else ""
        return base + "/app/v1/cover?p=" + p + tk
    }

    /** Поток /stream/… для плеера телефона — через порт API (токен в адресе: плеер ходит сам). */
    fun streamUrl(path: String): String {
        val tk = if (token.isNotBlank()) "&token=" + URLEncoder.encode(token, "UTF-8") else ""
        return base + "/app/v1/stream?p=" + URLEncoder.encode(path, "UTF-8") + tk
    }

    fun post(path: String, body: JSONObject): JSONObject =
        exec(req(path).post(body.toString().toRequestBody("application/json; charset=utf-8".toMediaType())).build())

    fun events(listener: EventSourceListener): EventSource {
        val r = req("/app/v1/events").header("Accept", "text/event-stream").build()
        return EventSources.createFactory(sseHttp).newEventSource(r, listener)
    }

    private fun exec(r: Request): JSONObject = try {
        http.newCall(r).execute().use { resp ->
            val text = resp.body?.string().orEmpty()
            val j = try {
                JSONObject(text)
            } catch (e: Exception) {
                JSONObject().put("ok", false).put("error", "HTTP ${resp.code}")
            }
            if (resp.code == 401) j.put("ok", false).put("error", "unauthorized")
            j
        }
    } catch (e: Exception) {
        JSONObject().put("ok", false).put("error", e.message ?: e.javaClass.simpleName).put("net", true)
    }

    companion object {
        /** «192.168.1.5» → «http://192.168.1.5:8088»; уже полный адрес не трогаем. */
        fun normalizeBase(s: String): String {
            var t = s.trim().trimEnd('/')
            if (t.isEmpty()) return ""
            if (!t.startsWith("http://") && !t.startsWith("https://")) t = "http://$t"
            if (!t.substringAfter("://").contains(":")) t += ":8088"
            return t
        }
    }
}
