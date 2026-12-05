package ru.dlnaemu.remote.data

import android.content.Context
import org.json.JSONObject
import ru.dlnaemu.remote.ui.SkinTheme
import java.io.ByteArrayInputStream
import java.io.File
import java.net.URLEncoder
import java.util.zip.ZipInputStream

/**
 * Скины приложения с сервера: скачать пакет (/app/v1/ui/bundle), распаковать в files/skins/<id>/ и держать
 * в телефоне. Следующий запуск показывает скин сразу, даже без связи с сервером; при подключении версия
 * сверяется с сервером (/app/v1/ui/manifest), и пакет перекачивается, только если скин там поменяли.
 */
object SkinStore {
    /** Скин без сервера — встроенное оформление приложения. */
    const val BUILTIN = "-"

    data class Info(val id: String, val name: String, val description: String, val version: String, val preview: String)
    data class Remote(val active: String, val skins: List<Info>)

    sealed class Result {
        data object Unchanged : Result()
        data object NoSkins : Result()
        data class Updated(val theme: SkinTheme) : Result()
        data class Failed(val message: String) : Result()
    }

    private const val MAX_TOTAL = 32L * 1024 * 1024

    private fun root(ctx: Context) = File(ctx.filesDir, "skins")
    private fun sp(ctx: Context) = ctx.getSharedPreferences("skin", Context.MODE_PRIVATE)
    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")

    fun cachedId(ctx: Context): String = sp(ctx).getString("id", "") ?: ""
    fun cachedVersion(ctx: Context): String = sp(ctx).getString("ver", "") ?: ""

    /** Скин из кэша телефона (null — ещё ни разу не скачивали). */
    fun loadCached(ctx: Context): SkinTheme? {
        val id = cachedId(ctx)
        if (id.isBlank()) return null
        val dir = File(root(ctx), id)
        val f = File(dir, "skin.json")
        if (!f.isFile) return null
        return try {
            SkinTheme.fromJson(id, cachedVersion(ctx), JSONObject(f.readText()), dir)
        } catch (_: Exception) {
            null
        }
    }

    /** Список скинов на сервере (для настроек). null — сервер старый или нет связи. */
    fun list(api: Api): Remote? {
        val j = api.get("/app/v1/ui/skins")
        if (!j.optBoolean("ok")) return null
        val arr = j.optJSONArray("skins")
        val out = ArrayList<Info>()
        if (arr != null) {
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                out.add(Info(o.str("id"), o.str("name"), o.str("description"), o.str("version"), o.str("preview")))
            }
        }
        return Remote(j.str("active"), out)
    }

    /**
     * Сверить скин с сервером и при необходимости скачать. [choice] — выбранный в приложении id
     * ("" — «как на сервере»). Блокирующий вызов: звать из Dispatchers.IO.
     */
    fun sync(ctx: Context, api: Api, choice: String): Result {
        val m = api.get("/app/v1/ui/manifest?skin=" + enc(choice))
        if (!m.optBoolean("ok")) {
            return if (m.optBoolean("net")) Result.Failed(m.optString("error")) else Result.NoSkins
        }
        val id = m.str("skin")
        var ver = m.str("version")
        if (id.isBlank()) return Result.NoSkins
        val dst = File(root(ctx), id)
        if (id == cachedId(ctx) && ver == cachedVersion(ctx) && File(dst, "skin.json").isFile) return Result.Unchanged

        return try {
            val bytes = api.fetch("/app/v1/ui/bundle?skin=" + enc(id)) { r ->
                val body = r.body
                if (!r.isSuccessful || body == null) throw IllegalStateException("HTTP ${r.code}")
                r.header("X-UI-Version")?.takeIf { it.isNotBlank() }?.let { ver = it }
                body.bytes()
            }
            val tmp = File(root(ctx), ".tmp-$id")
            tmp.deleteRecursively()
            tmp.mkdirs()
            unzip(bytes, tmp)
            if (!File(tmp, "skin.json").isFile) {
                tmp.deleteRecursively()
                return Result.Failed("skin.json")
            }
            dst.deleteRecursively()
            if (!tmp.renameTo(dst)) {
                tmp.copyRecursively(dst, overwrite = true)
                tmp.deleteRecursively()
            }
            // в телефоне держим только текущий скин
            root(ctx).listFiles()?.forEach { if (it.name != id) it.deleteRecursively() }
            sp(ctx).edit().putString("id", id).putString("ver", ver).apply()
            Result.Updated(SkinTheme.fromJson(id, ver, JSONObject(File(dst, "skin.json").readText()), dst))
        } catch (e: Exception) {
            Result.Failed(e.message ?: e.javaClass.simpleName)
        }
    }

    private fun unzip(bytes: ByteArray, dir: File) {
        val base = dir.canonicalPath + File.separator
        var total = 0L
        ZipInputStream(ByteArrayInputStream(bytes)).use { z ->
            while (true) {
                val e = z.nextEntry ?: break
                val out = File(dir, e.name)
                if (!out.canonicalPath.startsWith(base)) throw SecurityException("bad entry ${e.name}")
                if (e.isDirectory) {
                    out.mkdirs()
                    continue
                }
                out.parentFile?.mkdirs()
                out.outputStream().use { os ->
                    val buf = ByteArray(16 * 1024)
                    while (true) {
                        val n = z.read(buf)
                        if (n <= 0) break
                        total += n
                        if (total > MAX_TOTAL) throw IllegalStateException("skin too large")
                        os.write(buf, 0, n)
                    }
                }
            }
        }
    }
}
