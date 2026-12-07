package ru.dlnaemu.remote

import android.app.Application
import android.content.Context
import android.os.SystemClock
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.Response
import okhttp3.sse.EventSource
import okhttp3.sse.EventSourceListener
import org.json.JSONArray
import org.json.JSONObject
import ru.dlnaemu.remote.data.Api
import ru.dlnaemu.remote.data.CatFolder
import ru.dlnaemu.remote.data.CatPage
import ru.dlnaemu.remote.data.CatTrack
import ru.dlnaemu.remote.data.DlInfo
import ru.dlnaemu.remote.data.DlTarget
import ru.dlnaemu.remote.data.Discovery
import ru.dlnaemu.remote.data.FavPlaylist
import ru.dlnaemu.remote.data.LibraryData
import ru.dlnaemu.remote.data.Lyrics
import ru.dlnaemu.remote.data.ModesData
import ru.dlnaemu.remote.data.NowState
import ru.dlnaemu.remote.data.OpenPage
import ru.dlnaemu.remote.data.PhoneSave
import ru.dlnaemu.remote.data.Playlist
import ru.dlnaemu.remote.data.Prefs
import ru.dlnaemu.remote.data.QueueData
import ru.dlnaemu.remote.data.RadioNow
import ru.dlnaemu.remote.data.SearchCard
import ru.dlnaemu.remote.data.SearchPage
import ru.dlnaemu.remote.data.SkinStore
import ru.dlnaemu.remote.ui.Skin
import ru.dlnaemu.remote.ui.SkinTheme
import ru.dlnaemu.remote.data.StationList
import ru.dlnaemu.remote.data.TagEdit
import ru.dlnaemu.remote.data.TrackHit
import ru.dlnaemu.remote.data.VtLevel
import ru.dlnaemu.remote.data.VtNode
import ru.dlnaemu.remote.data.VtStation
import ru.dlnaemu.remote.play.PhonePlayer
import java.net.URLEncoder
import kotlin.time.Duration.Companion.milliseconds

class RemoteViewModel(app: Application) : AndroidViewModel(app) {

    enum class Conn { NONE, CONNECTING, ONLINE, OFFLINE }

    /** Где играет музыка: на ресивере или на самом телефоне. */
    enum class Device { RX, PHONE }

    /** Включённый на сервере ресивер — у каждого своя вкладка «Воспроизведения». */
    data class RxInfo(val id: String, val name: String, val model: String, val online: Boolean) {
        val label: String get() = model.ifBlank { name }
    }

    private val prefs = Prefs(app)

    // ---- подключение ----
    val serverUrl = MutableStateFlow(prefs.serverUrl)
    val token = MutableStateFlow(prefs.token)
    val conn = MutableStateFlow(Conn.NONE)
    val serverName = MutableStateFlow("")
    val now = MutableStateFlow(NowState())
    val device = MutableStateFlow(if (prefs.device == "phone") Device.PHONE else Device.RX)
    val receivers = MutableStateFlow<List<RxInfo>>(emptyList())
    val rxBrand = MutableStateFlow(prefs.rxBrand)
    /** Открыть в «Настройках» страницу веб-панели (шестерёнка на плеере → настройки ресивера). */
    val pendingWeb = MutableStateFlow("")
    /** Последнее состояние ресивера (SSE) — показывается, когда выбран ресивер. */
    private var rxNow = NowState()
    private val phone = PhonePlayer(app) { st -> if (device.value == Device.PHONE) now.value = st }
    val messages = MutableSharedFlow<String>(extraBufferCapacity = 8)

    // ---- настройки ----
    val volKeys = MutableStateFlow(prefs.volKeys)
    val keepOn = MutableStateFlow(prefs.keepOn)
    val found = MutableStateFlow<List<Discovery.Found>>(emptyList())
    val scanning = MutableStateFlow(false)

    // ---- медиатека ----
    val library = MutableStateFlow<LibraryData?>(null)
    val pins = MutableStateFlow(prefs.pins)
    val openPlaylist = MutableStateFlow<Playlist?>(null)
    val stations = MutableStateFlow<StationList?>(null)
    val launching = MutableStateFlow<String?>(null)

    // ---- очередь / поиск ----
    val queue = MutableStateFlow<QueueData?>(null)
    val queueLoading = MutableStateFlow(false)
    val queueError = MutableStateFlow("")
    val results = MutableStateFlow(SearchPage(emptyList(), emptyList(), emptyList(), 1, false))
    val searchMoreLoading = MutableStateFlow(false)
    private var lastSite = ""
    private var lastQuery = ""

    /** Карточка, в которую «провалились» из поиска (исполнитель / альбом); стек — чтобы вернуться назад. */
    data class OpenFrame(
        val site: String, val kind: String, val id: String, val title: String, val cover: String,
        val tab: String = "", val alb: String = "",
    )
    val openStack = MutableStateFlow<List<OpenFrame>>(emptyList())
    val openPage = MutableStateFlow<OpenPage?>(null)
    val openLoading = MutableStateFlow(false)
    val openError = MutableStateFlow("")
    private var openJob: Job? = null

    // ---- скачивание ----
    /** Что пользователь хочет скачать — открывает диалог выбора «на телефон / в хранилище сервера». */
    val dlAsk = MutableStateFlow<Pair<DlTarget, DlInfo>?>(null)
    val dlBusy = MutableStateFlow(0)
    val searching = MutableStateFlow(false)
    val searchError = MutableStateFlow("")

    // ---- «Каталоги» (папки и треки дерева сервера) ----
    val catActive = MutableStateFlow(false)
    val catPage = MutableStateFlow<CatPage?>(null)
    val catLoading = MutableStateFlow(false)
    val catError = MutableStateFlow("")

    // ---- правка / удаление локальных треков ----
    val tagEdit = MutableStateFlow<TagEdit?>(null)

    // ---- текст песни и ротация радио ----
    val lyrics = MutableStateFlow<Lyrics?>(null)
    val lyricsLoading = MutableStateFlow(false)
    val radioNow = MutableStateFlow<RadioNow?>(null)

    // ---- каталог vTuner ----
    val vtActive = MutableStateFlow(false)
    val vtStack = MutableStateFlow<List<VtNode>>(emptyList())
    val vtLevel = MutableStateFlow<VtLevel?>(null)
    val vtLoading = MutableStateFlow(false)
    val vtError = MutableStateFlow("")
    val favLists = MutableStateFlow<List<FavPlaylist>>(emptyList())

    // ---- режимы звука (быстрое меню на экране «Сейчас играет») ----
    val modes = MutableStateFlow<ModesData?>(null)

    // ---- мини-поиск на «Сейчас играет»: ищет только на площадке, откуда играет трек ----
    val whereSite = MutableStateFlow("")
    val miniResults = MutableStateFlow<List<TrackHit>>(emptyList())
    val miniSearching = MutableStateFlow(false)
    val miniError = MutableStateFlow("")
    private var miniJob: Job? = null

    // ---- скин (оформление с сервера) ----
    val skinChoice = MutableStateFlow(prefs.skinChoice)
    val skinList = MutableStateFlow<SkinStore.Remote?>(null)
    val skinBusy = MutableStateFlow(false)
    private var skinJob: Job? = null

    private var api: Api? = null
    private var catJob: Job? = null
    private var vtJob: Job? = null
    private var lyricsKey = ""
    private var es: EventSource? = null
    private var wanted = false
    private var retry = 0
    private var volGuard = 0L
    // громкость, которую задал пользователь и которую ресивер ещё не подтвердил (null — ждать нечего)
    private var volPending: Int? = null
    private var volBase: Int? = null        // что сообщал сервер до начала изменения
    private var volStepMode = false         // «+/−»: ресивер шагает по-своему — достаточно, что значение сдвинулось
    private var searchJob: Job? = null
    private val volCh = Channel<Int>(Channel.CONFLATED)

    init {
        if (device.value == Device.PHONE) {
            phone.connect()
            phone.publish()
        }
        // телефон: громкость меняют и кнопками телефона — раз в секунду перечитываем состояние плеера
        viewModelScope.launch {
            while (isActive) {
                delay(1000.milliseconds)
                if (device.value == Device.PHONE) phone.publish()
            }
        }
        // громкость: ползунок шлёт много значений — уходит только последнее, не чаще чем раз в ~90 мс
        viewModelScope.launch(Dispatchers.IO) {
            for (v in volCh) {
                api?.post("/app/v1/cmd", JSONObject().put("cmd", "vol_set").put("arg", v.toString()))
                delay(90.milliseconds)
            }
        }
    }

    // ===================================================================== подключение

    fun connect() {
        val url = serverUrl.value
        if (url.isBlank()) {
            conn.value = Conn.NONE
            return
        }
        wanted = true
        val a = api
        if (a == null || a.base != Api.normalizeBase(url)) api = Api(url, token.value).also { it.rx = rxBrand.value }
        if (es == null) openEvents()
    }

    fun disconnect() {
        wanted = false
        es?.cancel()
        es = null
    }

    fun saveServer(url: String, tok: String) {
        prefs.serverUrl = url.trim()
        prefs.token = tok.trim()
        serverUrl.value = prefs.serverUrl
        token.value = prefs.token
        es?.cancel()
        es = null
        api = null
        retry = 0
        library.value = null
        queue.value = null
        catPage.value = null
        catActive.value = false
        vtActive.value = false
        lyrics.value = null
        lyricsKey = ""
        rxNow = NowState()
        if (device.value == Device.RX) now.value = rxNow
        connect()
    }

    private fun openEvents() {
        val a = api ?: return
        conn.value = Conn.CONNECTING
        es = a.events(object : EventSourceListener() {
            override fun onEvent(eventSource: EventSource, id: String?, type: String?, data: String) {
                try {
                    when (type) {
                        "hello" -> {
                            serverName.value = JSONObject(data).optString("name")
                            onReceivers(JSONObject(data).optJSONArray("receivers"))
                            retry = 0
                            conn.value = Conn.ONLINE
                            syncSkin()                    // скин могли поменять на сервере, пока нас не было
                            onAuthProblems(JSONObject(data).optJSONArray("auth"))
                        }
                        // токен площадки перестал работать (или снова работает)
                        "auth" -> onAuthProblems(JSONObject(data).optJSONArray("problems"))
                        // скин поменяли на сервере прямо сейчас — подтягиваем без перезапуска приложения
                        "ui" -> syncSkin()
                        // включили / выключили ресивер на сервере, ресивер вышел в сеть
                        "receivers" -> onReceivers(JSONObject(data).optJSONArray("receivers"))
                        "state" -> {
                            val t = SystemClock.elapsedRealtime()
                            var s = NowState.fromJson(JSONObject(data), t)
                            // Пока ресивер не подтвердил новую громкость — показываем заданную пользователем.
                            // Раньше тут подставлялось rxNow.volume — то есть СТАРОЕ значение с сервера: ползунок
                            // откатывался, а следующие «+/−» считались от него. Ждём совпадения (или сдвига для
                            // «+/−»), но не дольше срока volGuard — дальше верим ресиверу.
                            val pend = volPending
                            if (pend != null) {
                                val got = s.volume
                                val confirmed = got != null && (got == pend || (volStepMode && got != volBase))
                                if (confirmed || t >= volGuard) volPending = null
                                else s = s.copy(volume = pend)
                            }
                            rxNow = s
                            if (device.value == Device.RX) now.value = s
                            conn.value = Conn.ONLINE
                        }
                    }
                } catch (_: Exception) {
                    // битое событие пропускаем — следующее исправит
                }
            }

            override fun onFailure(eventSource: EventSource, t: Throwable?, response: Response?) {
                dropped(eventSource, response?.code == 401)
            }

            override fun onClosed(eventSource: EventSource) {
                dropped(eventSource, false)
            }
        })
    }

    private fun dropped(src: EventSource, unauthorized: Boolean) {
        if (es !== src) return
        es = null
        conn.value = Conn.OFFLINE
        if (unauthorized) {
            messages.tryEmit(str(R.string.err_unauthorized))
            return
        }
        if (!wanted) return
        val d = minOf(8000L, 1000L shl minOf(retry, 3))
        retry++
        viewModelScope.launch {
            delay(d.milliseconds)
            if (wanted && es == null) openEvents()
        }
    }

    private fun str(id: Int): String = getApplication<Application>().getString(id)

    private fun failText(r: JSONObject): String {
        val e = r.optString("error").ifBlank { r.optString("reason") }
        return when {
            e == "unauthorized" -> str(R.string.err_unauthorized)
            r.optBoolean("net") -> str(R.string.err_network)
            e == "неизвестный метод" -> str(R.string.err_old_server)
            e.isBlank() -> str(R.string.err_generic)
            else -> e
        }
    }

    private fun toast(r: JSONObject) {
        messages.tryEmit(failText(r))
    }

    // ===================================================================== управление

    fun cmd(c: String, arg: String? = null) {
        if (device.value == Device.PHONE) {
            phone.cmd(c, arg)
            return
        }
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val body = JSONObject().put("cmd", c)
            if (arg != null) body.put("arg", arg)
            val r = a.post("/app/v1/cmd", body)
            if (!r.optBoolean("ok")) toast(r)
        }
    }

    fun togglePlay() {
        if (device.value == Device.PHONE) {
            phone.togglePlay()
            return
        }
        val playing = now.value.isPlaying
        now.update { it.copy(playing = !playing, recvAt = SystemClock.elapsedRealtime(), pos = it.position(SystemClock.elapsedRealtime())?.toInt(), posAge = 0.0) }
        cmd(if (playing) "pause" else "play")
    }

    fun next() = cmd("next")
    fun prev() = cmd("prev")
    fun toggleShuffle() = cmd("shuffle")
    fun toggleRepeat() = cmd("repeat")
    // в standby шлём идемпотентное power_on (повторное нажатие не выключит ресивер, пока он просыпается)
    fun togglePower() = cmd(if (device.value == Device.RX && now.value.standby) "power_on" else "power_toggle")
    fun toggleMute() {
        now.update { it.copy(mute = !(it.mute ?: false)) }
        cmd("mute_toggle")
    }

    fun listenGroup(g: String) = cmd("lm_group", g)

    fun seekTo(sec: Int) {
        val t = SystemClock.elapsedRealtime()
        now.update { it.copy(pos = sec, posAge = 0.0, recvAt = t) }
        cmd("seek", sec.toString())
    }

    fun setVolume(v: Int) {
        if (device.value == Device.PHONE) {
            phone.cmd("vol_set", v.toString())
            return
        }
        if (volPending == null) volBase = rxNow.volume
        volPending = v
        volStepMode = false
        volGuard = SystemClock.elapsedRealtime() + 3000
        now.update { it.copy(volume = v) }
        volCh.trySend(v)
    }

    fun volStep(delta: Int) {
        if (device.value == Device.PHONE) {
            now.update { s -> s.copy(volume = ((s.volume ?: 0) + delta * s.volumeStep).coerceAtLeast(0)) }
            cmd(if (delta > 0) "vol_up" else "vol_down")
            return
        }
        // верхнего предела нет: выше, чем позволяет сам ресивер, он всё равно не поднимется, а показания синхронизируются с ним
        val nv = ((now.value.volume ?: 0) + delta * now.value.volumeStep).coerceAtLeast(0)
        volBase = rxNow.volume
        volPending = nv
        volStepMode = true
        volGuard = SystemClock.elapsedRealtime() + 1500
        now.update { it.copy(volume = nv) }
        cmd(if (delta > 0) "vol_up" else "vol_down")
    }

    // ===================================================================== медиатека

    fun loadLibrary() {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val j = a.get("/app/v1/library")
            if (j.optBoolean("ok")) library.value = LibraryData.fromJson(j) else toast(j)
        }
    }

    fun pinnedIds(lib: LibraryData): List<String> {
        val ids = lib.radio.map { it.id }.toSet()
        return pins.value?.filter { it in ids } ?: lib.radio.filter { !it.recent }.take(4).map { it.id }
    }

    fun togglePin(p: Playlist) {
        val lib = library.value ?: return
        val cur = pinnedIds(lib).toMutableList()
        if (!cur.remove(p.id)) cur.add(p.id)
        pins.value = cur
        prefs.pins = cur
    }

    fun open(p: Playlist) {
        openPlaylist.value = p
        stations.value = null
        loadStations(p)
    }

    fun close() {
        openPlaylist.value = null
        stations.value = null
    }

    private fun loadStations(p: Playlist) {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val j = a.get("/app/v1/collection?kind=${p.kind}&id=" + enc(p.id))
            if (j.optBoolean("ok")) {
                if (openPlaylist.value?.id == p.id) stations.value = StationList.fromJson(j)
            } else toast(j)
        }
    }

    /** Радио — всегда на ресивере, даже когда выбран телефон (телефон играет только стриминги и каталоги). */
    private fun radioOnRx() {
        if (device.value == Device.PHONE) messages.tryEmit(str(R.string.radio_on_rx))
    }

    fun playStation(pid: String, idx: Int) {
        radioOnRx()
        launchPlay("st:$pid:$idx", JSONObject().put("kind", "radio").put("pid", pid).put("idx", idx), forceRx = true)
    }

    fun playQueue(key: String) {
        if (device.value == Device.PHONE) {
            key.toIntOrNull()?.let { phone.playIndex(it) }
            return
        }
        launchPlay("q:$key", JSONObject().put("kind", "queue").put("key", key))
    }

    /**
     * Запуск трека из поиска / карточки. [listArtistId] — трек выбран на странице исполнителя: дальше играет список
     * исполнителя; [albumId] — трек выбран в альбоме: дальше играет альбом. Без них сервер ищет альбом трека сам.
     */
    fun playHit(
        site: String, h: TrackHit, query: String,
        listArtistId: String = "", listArtistTitle: String = "", albumId: String = "",
    ) {
        val b = JSONObject().put("kind", "search").put("site", site).put("id", h.id)
            .put("title", h.title).put("artist", h.artist).put("album", h.album)
            .put("album_id", albumId.ifBlank { h.albumId })
            .put("duration", h.duration).put("page_url", h.pageUrl).put("query", query)
        if (listArtistId.isNotBlank()) b.put("list_artist_id", listArtistId).put("list_artist_title", listArtistTitle)
        launchPlay("s:${h.id}", b)
    }

    /** ▶ на карточке альбома / исполнителя — играть целиком. */
    fun playCard(site: String, kind: String, id: String, title: String) {
        val b = JSONObject().put("kind", "search").put("site", site).put("type", kind).put("id", id)
            .put("title", title).put("query", lastQuery)
        launchPlay("c:$id", b)
    }

    private fun launchPlay(key: String, body: JSONObject, forceRx: Boolean = false) {
        if (device.value == Device.PHONE && !forceRx) {
            localPlay(key, body)
            return
        }
        val a = api ?: return
        if (launching.value != null) return
        launching.value = key
        viewModelScope.launch(Dispatchers.IO) {
            val r = a.post("/app/v1/play", body)
            launching.value = null
            if (!r.optBoolean("ok")) {
                toast(r)
            } else {
                delay(1500.milliseconds)
                openPlaylist.value?.let { loadStations(it) }
                if (queue.value != null) loadQueue()
                if (library.value != null) loadLibrary()
            }
        }
    }

    /** Играть на телефоне: сервер собирает очередь (альбом / папка / плейлист радио), плеер телефона её играет. */
    private fun localPlay(key: String, body: JSONObject) {
        val a = api ?: return
        if (launching.value != null) return
        launching.value = key
        viewModelScope.launch(Dispatchers.IO) {
            val r = a.post("/app/v1/local/resolve", body)
            launching.value = null
            if (!r.optBoolean("ok")) {
                toast(r)
                return@launch
            }
            withContext(Dispatchers.Main) {
                phone.load(r, { p -> a.streamUrl(p) }, { c -> a.coverUrl(c) })
                if (queue.value != null) queue.value = phone.queue()
            }
        }
    }

    private fun onReceivers(arr: JSONArray?) {
        if (arr == null) return                       // старый сервер: один ресивер, как раньше
        val list = (0 until arr.length()).mapNotNull { i ->
            val o = arr.optJSONObject(i) ?: return@mapNotNull null
            RxInfo(o.optString("id"), o.optString("name"), o.optString("model"), o.optBoolean("online"))
        }.filter { it.id.isNotBlank() }
        receivers.value = list
        val cur = rxBrand.value
        if (list.isNotEmpty() && list.none { it.id == cur }) {
            // выбранного ресивера больше нет (или ещё не выбирали) — первый в сети, иначе первый
            viewModelScope.launch { selectRx((list.firstOrNull { it.online } ?: list.first()).id, quiet = true) }
        }
    }

    /** Вкладка ресивера: всё (состояние, команды, «Далее», запуск музыки) — только этого ресивера. */
    fun selectRx(brand: String, quiet: Boolean = false) {
        if (device.value != Device.RX) setDevice(Device.RX, quiet = true)
        if (brand == rxBrand.value && api?.rx == brand) return
        prefs.rxBrand = brand
        rxBrand.value = brand
        api?.rx = brand
        rxNow = NowState()
        now.value = rxNow
        volPending = null
        queue.value = null
        radioNow.value = null
        lyricsKey = ""
        // поток состояния — заново, уже для этого ресивера
        es?.cancel()
        es = null
        retry = 0
        if (wanted) openEvents()
        if (!quiet) receivers.value.firstOrNull { it.id == brand }?.let {
            messages.tryEmit(getApplication<Application>().getString(R.string.device_now_rx_named, it.label))
        }
    }

    fun openWeb(path: String) {
        pendingWeb.value = path
    }

    fun setDevice(d: Device) = setDevice(d, quiet = false)

    private fun setDevice(d: Device, quiet: Boolean) {
        if (d == device.value) return
        prefs.device = if (d == Device.PHONE) "phone" else "rx"
        device.value = d
        if (d == Device.PHONE) {
            phone.connect()
            phone.publish()
            if (!quiet) messages.tryEmit(str(R.string.device_now_phone))
        } else {
            // музыку телефона не обрываем: вкладка ресивера — это просто другой плеер (остановить — в шторке)
            now.value = rxNow
            if (!quiet) messages.tryEmit(str(R.string.device_now_rx))
        }
        queue.value = null
        lyricsKey = ""
    }

    /** «💾 Дослушать»: список, из которого ресивер играет трек, → «Недослушанное». */
    fun saveToContinue() {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val r = a.post("/app/v1/queue_save", JSONObject())
            if (r.optBoolean("ok")) {
                messages.tryEmit(getApplication<Application>().getString(R.string.save_continue_done, r.optInt("count")))
            } else toast(r)
        }
    }

    // ===================================================================== очередь

    fun loadQueue() {
        if (device.value == Device.PHONE) {
            val q = phone.queue()
            queue.value = q
            queueLoading.value = false
            queueError.value = if (q == null) str(R.string.phone_queue_empty) else ""
            return
        }
        val a = api ?: return
        queueLoading.value = true
        viewModelScope.launch(Dispatchers.IO) {
            val j = a.get("/app/v1/queue")
            queueLoading.value = false
            if (j.optBoolean("ok")) {
                queue.value = QueueData.fromJson(j)
                queueError.value = ""
            } else {
                queue.value = null
                queueError.value = j.optString("error").ifBlank { str(R.string.err_generic) }
            }
        }
    }

    // ===================================================================== поиск

    fun search(site: String, q: String) {
        searchJob?.cancel()
        val a = api ?: return
        if (q.trim().length < 2 || site.isBlank()) {
            results.value = SearchPage(emptyList(), emptyList(), emptyList(), 1, false)
            searchError.value = ""
            searching.value = false
            return
        }
        lastSite = site
        lastQuery = q.trim()
        searchJob = viewModelScope.launch(Dispatchers.IO) {
            searching.value = true
            searchMoreLoading.value = false
            val j = a.get("/app/v1/search?site=${enc(site)}&q=${enc(q.trim())}&page=1")
            searching.value = false
            if (j.optBoolean("ok")) {
                results.value = SearchPage.fromJson(j)
                searchError.value = ""
            } else {
                results.value = SearchPage(emptyList(), emptyList(), emptyList(), 1, false)
                searchError.value = j.optString("error").ifBlank { str(R.string.err_generic) }
            }
        }
    }

    /** Следующая страница треков поиска — дописывается к уже показанным. */
    fun searchMore() {
        val a = api ?: return
        val cur = results.value
        if (!cur.hasMore || searchMoreLoading.value || searching.value) return
        val site = lastSite
        val q = lastQuery
        searchMoreLoading.value = true
        searchJob = viewModelScope.launch(Dispatchers.IO) {
            val j = a.get("/app/v1/search?site=${enc(site)}&q=${enc(q)}&page=${cur.page + 1}")
            searchMoreLoading.value = false
            if (lastSite != site || lastQuery != q) return@launch      // за это время начали новый поиск
            if (j.optBoolean("ok")) {
                val next = SearchPage.fromJson(j)
                val have = cur.tracks.mapTo(HashSet()) { it.id }
                results.value = cur.copy(
                    tracks = cur.tracks + next.tracks.filter { it.id !in have },
                    page = next.page, hasMore = next.hasMore && next.tracks.isNotEmpty(),
                )
            } else {
                toast(j)
            }
        }
    }

    // ---- карточка исполнителя / альбома ----

    fun openCard(site: String, kind: String, card: SearchCard) {
        openStack.update { it + OpenFrame(site, kind, card.id, card.title, card.cover) }
        loadOpen(tab = "", page = 1, append = false)
    }

    fun openAlbumOf(album: ru.dlnaemu.remote.data.OpenAlbum) {
        val top = openStack.value.lastOrNull() ?: return
        openStack.update { it + OpenFrame(top.site, "album", album.id, album.title, album.cover) }
        loadOpen(tab = "", page = 1, append = false)
    }

    /** Вкладка внутри карточки (Альбомы / Синглы / Треки). */
    fun openTab(tab: String) {
        val top = openStack.value.lastOrNull() ?: return
        openStack.update { it.dropLast(1) + top.copy(tab = tab) }
        loadOpen(tab = tab, page = 1, append = false)
    }

    /** Группа без id (DriveMusic / Zaycev / PromoDJ группируют альбомы по названию): показать её треки. */
    fun openAlbumByName(name: String) {
        val top = openStack.value.lastOrNull() ?: return
        openStack.update { it + OpenFrame(top.site, top.kind, top.id, name, "", tab = "tracks", alb = name) }
        loadOpen(tab = "tracks", page = 1, append = false)
    }

    fun openMore() {
        val p = openPage.value ?: return
        if (openLoading.value || p.page >= p.pages) return
        loadOpen(tab = p.tab, page = p.page + 1, append = true)
    }

    fun openBack() {
        if (openStack.value.isEmpty()) return
        openJob?.cancel()
        openStack.update { it.dropLast(1) }
        if (openStack.value.isEmpty()) {
            openPage.value = null
            openError.value = ""
            openLoading.value = false
        } else {
            val t = openStack.value.last()
            loadOpen(tab = t.tab, page = 1, append = false)
        }
    }

    fun openClose() {
        openJob?.cancel()
        openStack.value = emptyList()
        openPage.value = null
        openError.value = ""
        openLoading.value = false
    }

    private fun loadOpen(tab: String, page: Int, append: Boolean) {
        val a = api ?: return
        val f = openStack.value.lastOrNull() ?: return
        openJob?.cancel()
        if (!append) openPage.value = null
        openError.value = ""
        openJob = viewModelScope.launch(Dispatchers.IO) {
            openLoading.value = true
            val j = a.get(
                "/app/v1/open?site=${enc(f.site)}&kind=${enc(f.kind)}&id=${enc(f.id)}&tab=${enc(tab)}" +
                    "&page=$page&alb=${enc(f.alb)}"
            )
            openLoading.value = false
            if (openStack.value.lastOrNull() != f.copy(tab = openStack.value.lastOrNull()?.tab ?: f.tab)) return@launch
            if (j.optBoolean("ok")) {
                val np = OpenPage.fromJson(j)
                val old = openPage.value
                openPage.value = if (append && old != null) {
                    np.copy(albums = old.albums + np.albums, tracks = old.tracks + np.tracks)
                } else np
            } else {
                openError.value = j.optString("error").ifBlank { str(R.string.err_generic) }
            }
        }
    }

    /** Трек из открытой карточки: исполнитель → играет его список, альбом → играет альбом. */
    fun playOpenTrack(h: TrackHit) {
        val f = openStack.value.lastOrNull() ?: return
        when {
            f.kind == "album" -> playHit(f.site, h, lastQuery, albumId = f.id)
            f.alb.isBlank() -> playHit(f.site, h, lastQuery, listArtistId = f.id, listArtistTitle = f.title)
            else -> playHit(f.site, h, lastQuery)
        }
    }

    // ===================================================================== обложки

    /** Адрес обложки, доступный приложению (обложки сервера идут через порт API). */
    fun coverUrl(raw: String): String = api?.coverUrl(raw) ?: raw

    // ===================================================================== скачивание

    /**
     * Кнопка «Скачать». Если на сервере указана папка загрузок — спрашиваем: на телефон или в хранилище сервера;
     * если не указана — сразу качаем на телефон.
     */
    fun askDownload(t: DlTarget) {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val j = a.get("/app/v1/downloads")
            val info = if (j.optBoolean("ok")) DlInfo.fromJson(j) else null
            val local = t.site == "files"
            if (info != null && info.enabled && !local) {
                dlAsk.value = t to info
            } else {
                saveToPhone(t, "")
            }
        }
    }

    fun dismissDownload() {
        dlAsk.value = null
    }

    fun downloadToServer(t: DlTarget, fmt: String) {
        dlAsk.value = null
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val r = a.post(
                "/app/v1/download",
                JSONObject().put("kind", t.kind).put("site", t.site).put("id", t.id).put("artist", t.artist)
                    .put("title", t.title).put("album", t.album).put("page_url", t.pageUrl).put("fmt", fmt)
            )
            if (r.optBoolean("ok", false) || r.has("job") || r.has("id")) {
                messages.tryEmit(str(R.string.dl_queued))
            } else {
                toast(r)
            }
        }
    }

    fun downloadToPhone(t: DlTarget, fmt: String) {
        dlAsk.value = null
        viewModelScope.launch(Dispatchers.IO) { saveToPhone(t, fmt) }
    }

    private fun saveToPhone(t: DlTarget, fmt: String) {
        val a = api ?: return
        dlBusy.update { it + 1 }
        messages.tryEmit(str(R.string.dl_phone_started))
        try {
            val path = "/app/v1/dl_file?site=${enc(t.site)}&id=${enc(t.id)}&artist=${enc(t.artist)}" +
                "&title=${enc(t.title)}&album=${enc(t.album)}&page_url=${enc(t.pageUrl)}&fmt=${enc(fmt)}"
            val where = a.fetch(path) { resp ->
                val body = resp.body
                if (!resp.isSuccessful || body == null) {
                    val txt = body?.string().orEmpty()
                    val err = try { JSONObject(txt).optString("error") } catch (_: Exception) { "" }
                    throw IllegalStateException(err.ifBlank { "HTTP ${resp.code}" })
                }
                val name = java.net.URLDecoder.decode(resp.header("X-File-Name").orEmpty(), "UTF-8")
                    .ifBlank { "${t.artist} - ${t.title}.mp3" }
                val mime = resp.header("Content-Type")?.substringBefore(';')?.trim().orEmpty()
                    .ifBlank { "audio/mpeg" }
                PhoneSave.save(getApplication(), name, mime, body) + "/" + name
            }
            messages.tryEmit(str(R.string.dl_phone_done) + " " + where)
        } catch (e: Exception) {
            messages.tryEmit(str(R.string.dl_failed) + ": " + (e.message ?: ""))
        } finally {
            dlBusy.update { it - 1 }
        }
    }

    // ===================================================================== каталоги

    fun openCatalog(id: String = "0") {
        catActive.value = true
        vtActive.value = false
        openPlaylist.value = null
        loadCat(id, 0, false)
    }

    fun catGo(id: String) = loadCat(id, 0, false)

    fun catBack() {
        val p = catPage.value
        if (p == null || p.root || p.parentId.isBlank()) closeCatalog() else loadCat(p.parentId, 0, false)
    }

    fun closeCatalog() {
        catJob?.cancel()
        catActive.value = false
        catPage.value = null
        catError.value = ""
        catLoading.value = false
    }

    fun catMore() {
        val p = catPage.value ?: return
        if (!p.hasMore || catLoading.value) return
        loadCat(p.id, p.next, true)
    }

    private fun loadCat(id: String, start: Int, append: Boolean) {
        val a = api ?: return
        catJob?.cancel()
        catLoading.value = true
        catError.value = ""
        catJob = viewModelScope.launch(Dispatchers.IO) {
            val loc = if (device.value == Device.PHONE) "&local=1" else ""
            val j = a.get("/app/v1/browse?id=" + enc(id) + "&start=" + start + loc)
            if (!isActive) return@launch
            catLoading.value = false
            if (j.optBoolean("ok")) {
                val page = CatPage.fromJson(j)
                val cur = catPage.value
                catPage.value = if (append && cur != null && cur.id == page.id) cur.plus(page) else page
            } else {
                catError.value = failText(j)
            }
        }
    }

    /** Волна Deezer Flow: включаем сразу (первый слот), список треков не открываем — он подгружается динамически. */
    fun playWave(f: CatFolder) {
        val b = JSONObject().put("kind", "browse").put("id", f.waveId)
            .put("title", f.title).put("url", f.waveUrl)
            .put("parent", f.id).put("idx", 0).put("trail", f.waveTrail)
        launchPlay("c:${f.id}", b)
    }

    fun playCatTrack(t: CatTrack) {
        val p = catPage.value ?: return
        val b = JSONObject().put("kind", "browse").put("id", t.id)
            .put("title", t.full.ifBlank { t.title }).put("url", t.url)
            .put("parent", p.id).put("idx", t.idx).put("trail", p.trail)
        launchPlay("c:${t.id}", b)
    }

    // ===================================================================== локальные файлы: теги и удаление

    /** Трек из папки локальных файлов сервера (id вида file:… / files:…). */
    fun isLocal(t: CatTrack): Boolean = t.id.startsWith("file:") || t.id.startsWith("files:")

    private fun fileError(j: JSONObject): String {
        val f = j.optJSONArray("failed")?.optJSONObject(0)?.optString("error").orEmpty()
        if (f.isNotBlank()) return f
        val e = j.optJSONArray("errors")?.optJSONObject(0)?.optString("error").orEmpty()
        return e.ifBlank { failText(j) }
    }

    fun openTagEditor(t: CatTrack) {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val j = a.post("/app/v1/files/tags_get", JSONObject().put("items", JSONArray().put(t.id)))
            if (!j.optBoolean("ok")) {
                toast(j)
                return@launch
            }
            if (j.optInt("readable") < 1) {
                val e = fileError(j)
                messages.tryEmit(if (e == str(R.string.err_generic)) str(R.string.tags_unsupported) else e)
                return@launch
            }
            val keys = ArrayList<String>()
            j.optJSONArray("fields")?.let { for (i in 0 until it.length()) keys.add(it.optString(i)) }
            val lab = j.optJSONObject("labels")
            val com = j.optJSONObject("common")
            val labels = keys.associateWith { k -> lab?.optString(k).orEmpty().ifBlank { k } }
            val values = keys.associateWith { k -> if (com == null || com.isNull(k)) "" else com.optString(k, "") }
            tagEdit.value = TagEdit(t, keys, labels, values)
        }
    }

    fun closeTagEditor() {
        tagEdit.value = null
    }

    /** [changes] — только изменённые поля; пустой набор — просто закрыть окно. */
    fun saveTags(t: CatTrack, changes: Map<String, String>) {
        val a = api ?: return
        if (changes.isEmpty()) {
            tagEdit.value = null
            return
        }
        viewModelScope.launch(Dispatchers.IO) {
            val ch = JSONObject()
            for ((k, v) in changes) ch.put(k, v)
            val j = a.post("/app/v1/files/tags_set", JSONObject().put("items", JSONArray().put(t.id)).put("changes", ch))
            if (j.optBoolean("ok")) {
                tagEdit.value = null
                messages.tryEmit(str(R.string.tags_saved))
                catPage.value?.let { loadCat(it.id, 0, false) }
            } else {
                messages.tryEmit(fileError(j))
            }
        }
    }

    fun deleteTrack(t: CatTrack) {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val j = a.post("/app/v1/files/delete", JSONObject().put("items", JSONArray().put(t.id)))
            if (j.optBoolean("ok")) {
                messages.tryEmit(str(R.string.track_deleted))
                catPage.value?.let { loadCat(it.id, 0, false) }
            } else {
                messages.tryEmit(fileError(j))
            }
        }
    }

    // ===================================================================== текст песни, ротация радио

    fun loadLyrics(s: NowState) {
        val a = api ?: return
        val key = listOf(s.title, s.artist, s.album, (s.dur ?: 0).toString()).joinToString("|")
        if (key == lyricsKey) return
        lyricsKey = key
        lyrics.value = null
        if (s.title.isBlank() || s.stream) {
            lyricsLoading.value = false
            return
        }
        lyricsLoading.value = true
        viewModelScope.launch(Dispatchers.IO) {
            val j = a.get(
                "/app/v1/lyrics?artist=" + enc(s.artist) + "&title=" + enc(s.title) +
                    "&album=" + enc(s.album) + "&duration=" + (s.dur ?: 0)
            )
            if (lyricsKey != key) return@launch
            lyrics.value = if (j.optBoolean("net")) {
                Lyrics(false, false, "", emptyList(), "", failText(j))
            } else {
                Lyrics.fromJson(j)
            }
            lyricsLoading.value = false
        }
    }

    fun loadRadioNow() {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val j = a.get("/app/v1/radio_now")
            radioNow.value = if (j.optBoolean("net")) null else RadioNow.fromJson(j)
        }
    }

    // ===================================================================== каталог vTuner

    fun openVt() {
        vtActive.value = true
        catActive.value = false
        openPlaylist.value = null
        vtStack.value = emptyList()
        vtLevel.value = null
        vtError.value = ""
    }

    fun closeVt() {
        vtJob?.cancel()
        vtActive.value = false
        vtStack.value = emptyList()
        vtLevel.value = null
        vtError.value = ""
        vtLoading.value = false
    }

    fun vtBack() {
        val st = vtStack.value
        if (st.isEmpty()) {
            closeVt()
            return
        }
        val n = st.dropLast(1)
        vtStack.value = n
        if (n.isEmpty()) {
            vtJob?.cancel()
            vtLevel.value = null
            vtError.value = ""
            vtLoading.value = false
        } else {
            loadVt(n.last())
        }
    }

    fun vtReload() {
        vtStack.value.lastOrNull()?.let { loadVt(it) }
    }

    fun vtGo(node: VtNode) {
        vtStack.value = vtStack.value + node
        loadVt(node)
    }

    private fun loadVt(n: VtNode) {
        val a = api ?: return
        vtJob?.cancel()
        vtLoading.value = true
        vtError.value = ""
        vtLevel.value = null
        vtJob = viewModelScope.launch(Dispatchers.IO) {
            val j = a.get("/app/v1/radio_vt?by=" + enc(n.by) + "&path=" + enc(n.path))
            if (!isActive) return@launch
            vtLoading.value = false
            if (j.optBoolean("ok")) vtLevel.value = VtLevel.fromJson(j) else vtError.value = failText(j)
        }
    }

    fun playVt(s: VtStation) {
        radioOnRx()
        launchPlay("v:${s.id}", JSONObject().put("kind", "vtuner").put("id", s.id).put("k", s.k).put("name", s.name), forceRx = true)
    }

    fun loadFavLists() {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val j = a.get("/app/v1/vt_playlists")
            if (j.optBoolean("ok")) {
                val arr = j.optJSONArray("playlists")
                val out = ArrayList<FavPlaylist>()
                if (arr != null) {
                    for (i in 0 until arr.length()) {
                        val o = arr.optJSONObject(i) ?: continue
                        out.add(FavPlaylist(o.optString("id"), o.optString("title"), o.optInt("count")))
                    }
                }
                favLists.value = out
            } else {
                toast(j)
            }
        }
    }

    fun vtFav(s: VtStation, pid: String, newTitle: String) {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val body = JSONObject().put("id", s.id).put("k", s.k).put("name", s.name)
            if (newTitle.isNotBlank()) body.put("new_title", newTitle) else body.put("pid", pid)
            val r = a.post("/app/v1/vt_fav", body)
            if (r.optBoolean("ok")) {
                messages.tryEmit(r.optString("message").ifBlank { str(R.string.fav_added) })
                loadLibrary()
            } else {
                toast(r)
            }
        }
    }

    // ===================================================================== режимы звука, перезапуск, веб-страницы

    /** Адрес сервера для встроенных страниц веб-панели (WebView). */
    fun webBase(): String = api?.base.orEmpty()

    fun loadModes() {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val j = a.get("/app/v1/modes")
            if (j.optBoolean("ok")) modes.value = ModesData.fromJson(j)
        }
    }

    fun setMode(id: String) {
        cmd("listen", id)
        viewModelScope.launch {
            delay(900.milliseconds)
            loadModes()
        }
    }

    fun restartServer() {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val r = a.post("/app/v1/restart", JSONObject())
            if (r.optBoolean("ok")) messages.tryEmit(str(R.string.restarting)) else toast(r)
        }
    }

    // ===================================================================== мини-поиск

    /** Узнаём, откуда сейчас играет трек (площадка или локальные файлы); для радио и неизвестных источников — пусто. */
    fun loadWhere() {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val j = a.get("/app/v1/where")
            val site = if (j.optBoolean("ok")) j.optString("site") else ""
            if (site != whereSite.value) {
                whereSite.value = site
                miniResults.value = emptyList()
                miniError.value = ""
            }
        }
    }

    fun miniSearch(q: String) {
        val a = api ?: return
        val site = whereSite.value
        miniJob?.cancel()
        if (site.isBlank() || q.trim().length < 2) {
            miniResults.value = emptyList()
            miniError.value = ""
            miniSearching.value = false
            return
        }
        miniJob = viewModelScope.launch(Dispatchers.IO) {
            miniSearching.value = true
            val j = a.get("/app/v1/search?site=" + enc(site) + "&q=" + enc(q.trim()) + "&cards=0")
            if (!isActive) return@launch
            miniSearching.value = false
            if (j.optBoolean("ok")) {
                miniResults.value = TrackHit.listFrom(j)
                miniError.value = ""
            } else {
                miniResults.value = emptyList()
                miniError.value = failText(j)
            }
        }
    }

    // ===================================================================== таймер сна

    /** Когда ресивер выключится по таймеру сна (System.currentTimeMillis), 0 — таймера нет. */
    val sleepUntil = MutableStateFlow(0L)

    fun sleepTimer(minutes: Int) {
        if (device.value == Device.PHONE) return
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val r = a.post("/app/v1/cmd", JSONObject().put("cmd", "sleep").put("arg", minutes.toString()))
            if (!r.optBoolean("ok")) {
                toast(r)
                return@launch
            }
            // ресивер мог округлить (Yamaha — 30/60/90/120 мин, старый Pioneer — 30/60/90): показываем, что он поставил
            val m = if (r.has("sleep")) r.optInt("sleep", minutes) else minutes
            sleepUntil.value = if (m > 0) System.currentTimeMillis() + m * 60_000L else 0L
            messages.tryEmit(
                if (m <= 0) str(R.string.sleep_off)
                else getApplication<Application>().getString(R.string.sleep_set, m)
            )
        }
    }

    // ===================================================================== токены площадок

    private var authShown = setOf<String>()

    /** Сервер сообщил, что вход на площадку не удался (токен просрочен / отозван) — показываем один раз на сбой. */
    private fun onAuthProblems(arr: org.json.JSONArray?) {
        val now = HashMap<String, String>()
        if (arr != null) {
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val site = o.optString("site")
                if (site.isNotBlank()) {
                    now[site] = getApplication<Application>().getString(R.string.auth_failed, o.optString("title", site), o.optString("error"))
                }
            }
        }
        now.filterKeys { it !in authShown }.values.forEach { messages.tryEmit(it) }
        authShown = now.keys
    }

    // ===================================================================== скин

    /** Сверить скин с сервером; новый — скачать, закэшировать и сразу применить. */
    fun syncSkin(announce: Boolean = true) {
        val a = api ?: return
        val choice = skinChoice.value
        if (choice == SkinStore.BUILTIN) return
        if (skinJob?.isActive == true) return
        skinJob = viewModelScope.launch(Dispatchers.IO) {
            skinBusy.value = true
            val r = SkinStore.sync(getApplication(), a, choice)
            skinBusy.value = false
            when (r) {
                is SkinStore.Result.Updated -> {
                    val hadServerSkin = Skin.cur.version.isNotBlank()     // первый скачанный скин — без сообщения
                    withContext(Dispatchers.Main) { Skin.apply(r.theme) }
                    if (announce && hadServerSkin) messages.tryEmit(getApplication<Application>().getString(R.string.skin_updated, r.theme.name))
                }
                is SkinStore.Result.Unchanged -> {
                    // кэш свежий, но мог быть не применён (например, после выбора «встроенный» и обратно)
                    if (Skin.cur.id != SkinStore.cachedId(getApplication()) || Skin.cur.version != SkinStore.cachedVersion(getApplication())) {
                        SkinStore.loadCached(getApplication())?.let { t -> withContext(Dispatchers.Main) { Skin.apply(t) } }
                    }
                }
                else -> Unit                                   // старый сервер / нет связи — остаёмся на кэше
            }
        }
    }

    fun loadSkins() {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) { skinList.value = SkinStore.list(a) }
    }

    fun setSkinChoice(id: String) {
        prefs.skinChoice = id
        skinChoice.value = id
        if (id == SkinStore.BUILTIN) {
            skinJob?.cancel()
            Skin.apply(SkinTheme.DEFAULT)
        } else {
            skinJob?.cancel()
            syncSkin(announce = true)
        }
    }

    /** Сделать скин скином по умолчанию для всех телефонов (пишет mobile_skins/active.txt на сервере). */
    fun makeSkinDefault(id: String) {
        val a = api ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val r = a.post("/app/v1/ui/default", JSONObject().put("skin", id))
            if (r.optBoolean("ok")) {
                messages.tryEmit(str(R.string.skin_made_default))
                skinList.value = SkinStore.list(a)
            } else toast(r)
        }
    }

    // ===================================================================== настройки

    fun setVolKeys(v: Boolean) {
        prefs.volKeys = v
        volKeys.value = v
    }

    fun setKeepOn(v: Boolean) {
        prefs.keepOn = v
        keepOn.value = v
    }

    fun scan(ctx: Context) {
        if (scanning.value) return
        scanning.value = true
        found.value = emptyList()
        viewModelScope.launch {
            found.value = Discovery.scan(ctx)
            scanning.value = false
        }
    }

    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")

    override fun onCleared() {
        phone.release()                          // служба доиграет сама; управление — из уведомления
        es?.cancel()
        super.onCleared()
    }
}
