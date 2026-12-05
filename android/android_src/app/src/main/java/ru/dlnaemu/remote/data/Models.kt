package ru.dlnaemu.remote.data

import org.json.JSONArray
import org.json.JSONObject

internal fun JSONObject.str(k: String): String = if (isNull(k)) "" else optString(k, "")
internal fun JSONObject.intOrNull(k: String): Int? = if (isNull(k)) null else optInt(k)
internal fun JSONObject.boolOrNull(k: String): Boolean? = if (isNull(k)) null else optBoolean(k)

internal fun <T> JSONArray?.mapObjects(f: (JSONObject) -> T): List<T> {
    if (this == null) return emptyList()
    val out = ArrayList<T>(length())
    for (i in 0 until length()) optJSONObject(i)?.let { out.add(f(it)) }
    return out
}

/** Состояние ресивера, как его присылает сервер (event: state). */
data class NowState(
    val online: Boolean = false,
    val connecting: Boolean = true,
    val standby: Boolean = false,
    val host: String = "",
    val model: String = "",
    val title: String = "",
    val artist: String = "",
    val album: String = "",
    val year: String = "",
    val cover: String = "",
    val quality: String = "",
    val source: String = "",
    val otherInput: Boolean = false,
    val playing: Boolean? = null,
    val stream: Boolean = false,
    val pos: Int? = null,
    val dur: Int? = null,
    val posAge: Double = 0.0,
    val volume: Int? = null,
    val volumeMax: Int = 100,
    /** Показание на дисплее ресивера = volume × volumeUnit (у моделей с шагом 0,5 — 0.5). */
    val volumeUnit: Double = 1.0,
    /** Шаг кнопок и крутилки в единицах volume (из настройки сервера «Шаг громкости»). */
    val volumeStep: Int = 1,
    val mute: Boolean? = null,
    val repeat: String? = null,
    val shuffle: String? = null,
    val listeningName: String = "",
    /** Марка ресивера и что он умеет (поле caps): кнопок, которых у него нет, приложение не показывает. */
    val brand: String = "",
    val canModes: Boolean = false,
    val canSeek: Boolean = true,
    /** Таймер сна: есть у всех марок, кроме старых Pioneer, которые не ответили на ?SAB. Старый сервер — по марке. */
    val canSleep: Boolean = true,
    val canShuffleRepeat: Boolean = true,
    val hasMetadata: Boolean = true,
    /** Площадка и id играющего трека (для «Скачать»); пусто — радио, локальный файл и т.п. */
    val site: String = "",
    val tid: String = "",
    /** "match" — трек площадки подменён найденным файлом на накопителе, "file" — это локальный файл, "" — стриминг. */
    val local: String = "",
    val localName: String = "",
    /** SystemClock.elapsedRealtime() в момент получения — от него идёт плавное движение полосы времени. */
    val recvAt: Long = 0L,
) {
    val hasTrack: Boolean get() = online && !standby && !otherInput && title.isNotBlank()
    val shuffleOn: Boolean get() = shuffle != null && shuffle != "-"
    val repeatOn: Boolean get() = repeat != null && repeat != "-"
    val canDownload: Boolean get() = site.isNotBlank() && tid.isNotBlank() && !stream
    val isPlaying: Boolean get() = playing == true

    /** Позиция трека сейчас, с: сервер присылает pos и pos_age, дальше двигаем по своим часам. */
    fun position(nowMs: Long): Float? {
        val p = pos ?: return null
        var s = p + posAge.toFloat()
        if (playing == true && recvAt > 0) s += (nowMs - recvAt) / 1000f
        dur?.let { s = s.coerceAtMost(it.toFloat()) }
        return s.coerceAtLeast(0f)
    }

    companion object {
        fun fromJson(o: JSONObject, recvAt: Long): NowState {
            val caps = o.optJSONObject("caps")
            return fromJson(o, recvAt, caps)
        }

        private fun fromJson(o: JSONObject, recvAt: Long, caps: JSONObject?): NowState = NowState(
            online = o.optBoolean("online"),
            connecting = o.optBoolean("connecting"),
            standby = o.optBoolean("standby"),
            host = o.str("host"),
            model = o.str("model"),
            title = o.str("title"),
            artist = o.str("artist"),
            album = o.str("album"),
            year = o.str("year"),
            cover = o.str("cover"),
            quality = o.str("quality"),
            source = o.str("source"),
            otherInput = o.optBoolean("other_input"),
            playing = o.boolOrNull("playing"),
            stream = o.optBoolean("stream"),
            pos = o.intOrNull("pos"),
            dur = o.intOrNull("dur"),
            posAge = o.optDouble("pos_age", 0.0),
            volume = o.intOrNull("volume"),
            volumeMax = o.optInt("volume_max", 100).coerceAtLeast(1),
            volumeUnit = o.optDouble("volume_unit", 1.0).let { if (it.isNaN() || it <= 0.0) 1.0 else it },
            volumeStep = o.optInt("volume_step", 1).coerceAtLeast(1),
            mute = o.boolOrNull("mute"),
            repeat = if (o.isNull("repeat")) null else o.optString("repeat"),
            shuffle = if (o.isNull("shuffle")) null else o.optString("shuffle"),
            listeningName = o.str("listening_name"),
            brand = o.str("brand"),
            canModes = caps?.optBoolean("modes", false) ?: false,
            canSeek = caps?.optBoolean("seek", true) ?: true,
            canSleep = if (caps?.has("sleep") == true) caps.optBoolean("sleep", true)
                else o.optString("brand").lowercase() !in setOf("pioneer", "denon", "marantz"),
            canShuffleRepeat = caps?.optBoolean("shuffle_repeat", true) ?: true,
            hasMetadata = caps?.optBoolean("metadata", true) ?: true,
            site = o.str("site"),
            tid = o.str("tid"),
            local = o.str("local"),
            localName = o.str("local_name"),
            recvAt = recvAt,
        )
    }
}

data class Playlist(val kind: String, val id: String, val title: String, val count: Int, val recent: Boolean)
data class Site(val id: String, val title: String)

data class LibraryData(val radio: List<Playlist>, val sites: List<Site>, val curPid: String, val curIdx: Int) {
    companion object {
        fun fromJson(o: JSONObject) = LibraryData(
            radio = o.optJSONArray("radio").mapObjects {
                Playlist(it.str("kind"), it.str("id"), it.str("title"), it.optInt("count"), it.optBoolean("recent"))
            },
            sites = o.optJSONArray("sites").mapObjects { Site(it.str("id"), it.str("title")) },
            curPid = o.str("cur_pid"),
            curIdx = o.optInt("cur_idx", -1),
        )
    }
}

data class Station(val pid: String, val idx: Int, val title: String, val current: Boolean)
data class StationList(val kind: String, val id: String, val title: String, val items: List<Station>) {
    companion object {
        fun fromJson(o: JSONObject) = StationList(
            kind = o.str("kind"), id = o.str("id"), title = o.str("title"),
            items = o.optJSONArray("items").mapObjects {
                Station(it.str("pid"), it.optInt("idx"), it.str("title"), it.optBoolean("current"))
            },
        )
    }
}

data class QueueItem(
    val key: String, val title: String, val artist: String, val album: String,
    val duration: Int, val cover: String, val current: Boolean, val playable: Boolean,
)

data class QueueData(
    val title: String, val index: Int, val total: Int, val items: List<QueueItem>,
    /** Папка играющего трека в «Каталогах» (id) и цепочка «Корень → … → папка». */
    val folder: String = "", val chain: List<CatCrumb> = emptyList(),
) {
    companion object {
        fun fromJson(o: JSONObject) = QueueData(
            title = o.str("title"), index = o.optInt("index"), total = o.optInt("total"),
            folder = o.str("folder"),
            chain = o.optJSONArray("chain").mapObjects { CatCrumb(it.str("id"), it.str("title")) },
            items = o.optJSONArray("items").mapObjects {
                QueueItem(
                    key = it.str("key"), title = it.str("title"), artist = it.str("artist"), album = it.str("album"),
                    duration = it.optInt("duration"), cover = it.str("cover"),
                    current = it.optBoolean("current"), playable = it.optBoolean("playable"),
                )
            },
        )
    }
}

data class TrackHit(
    val id: String, val title: String, val artist: String, val album: String,
    val albumId: String, val duration: Int, val pageUrl: String, val folder: String,
    val cover: String = "",
) {
    companion object {
        fun listFrom(o: JSONObject): List<TrackHit> = o.optJSONArray("tracks").mapObjects {
            TrackHit(
                id = it.str("id"), title = it.str("title"), artist = it.str("artist"), album = it.str("album"),
                albumId = it.str("album_id"), duration = it.optInt("duration"),
                pageUrl = it.str("page_url"), folder = it.str("folder"), cover = it.str("cover"),
            )
        }
    }
}

/** Карточка исполнителя или альбома в результатах поиска. */
data class SearchCard(val id: String, val title: String, val subtitle: String, val cover: String)

/** Страница результатов поиска: треки постранично + (на первой странице) исполнители и альбомы. */
data class SearchPage(
    val tracks: List<TrackHit>, val artists: List<SearchCard>, val albums: List<SearchCard>,
    val page: Int, val hasMore: Boolean,
) {
    companion object {
        fun fromJson(o: JSONObject): SearchPage {
            fun cards(k: String) = o.optJSONArray(k).mapObjects {
                SearchCard(it.str("id"), it.str("title"), it.str("subtitle"), it.str("cover"))
            }
            return SearchPage(
                tracks = TrackHit.listFrom(o), artists = cards("artists"), albums = cards("albums"),
                page = o.optInt("page", 1), hasMore = o.optBoolean("has_more"),
            )
        }
    }
}

/** Альбом / сингл на странице исполнителя. */
data class OpenAlbum(val id: String, val title: String, val year: String, val nb: Int, val cover: String)

/** Одна страница карточки исполнителя или альбома (вкладки «Альбомы · Синглы · Треки»). */
data class OpenPage(
    val tab: String, val page: Int, val pages: Int, val total: Int, val hasTabs: Boolean,
    val albumsCount: Int, val singlesCount: Int, val tracksCount: Int,
    val albums: List<OpenAlbum>, val tracks: List<TrackHit>,
) {
    companion object {
        fun fromJson(o: JSONObject): OpenPage {
            val c = o.optJSONObject("counts")
            return OpenPage(
                tab = o.str("tab"), page = o.optInt("page", 1), pages = o.optInt("pages", 1), total = o.optInt("total"),
                hasTabs = o.optBoolean("has_tabs"),
                albumsCount = c?.optInt("albums") ?: 0, singlesCount = c?.optInt("singles") ?: 0,
                tracksCount = c?.optInt("tracks") ?: 0,
                albums = o.optJSONArray("albums").mapObjects {
                    OpenAlbum(it.str("id"), it.str("title"), it.str("year"), it.optInt("nb"), it.str("cover"))
                },
                tracks = TrackHit.listFrom(o),
            )
        }
    }
}

/** Что именно скачивают. kind: track | album | album_of_track. */
data class DlTarget(
    val site: String, val id: String, val artist: String, val title: String,
    val album: String = "", val pageUrl: String = "", val kind: String = "track",
)

/** Состояние загрузок на сервере: включены ли (папка в Настройки → Загрузки), какая папка, форматы площадок. */
data class DlInfo(val enabled: Boolean, val dir: String, val formats: Map<String, List<Pair<String, String>>>) {
    companion object {
        fun fromJson(o: JSONObject): DlInfo {
            val m = HashMap<String, List<Pair<String, String>>>()
            val sites = o.optJSONObject("sites")
            if (sites != null) {
                for (k in sites.keys()) {
                    m[k] = sites.optJSONArray(k).mapObjects { it.str("id") to it.str("label") }
                }
            }
            return DlInfo(o.optBoolean("enabled"), o.str("dir"), m)
        }
    }
}


// ======================================================================== текст песни

data class LyricLine(val t: Float, val text: String)

data class Lyrics(
    val found: Boolean,
    val instrumental: Boolean,
    val source: String,
    val synced: List<LyricLine>,
    val plain: String,
    val message: String = "",
) {
    companion object {
        fun fromJson(o: JSONObject): Lyrics {
            if (!o.optBoolean("ok", true)) return Lyrics(false, false, "", emptyList(), "", o.str("error"))
            val arr = o.optJSONArray("synced")
            val lines = ArrayList<LyricLine>()
            if (arr != null) {
                for (i in 0 until arr.length()) {
                    val p = arr.optJSONArray(i) ?: continue
                    lines.add(LyricLine(p.optDouble(0, 0.0).toFloat(), p.optString(1, "")))
                }
            }
            return Lyrics(
                found = o.optBoolean("found"), instrumental = o.optBoolean("instrumental"),
                source = o.str("source"), synced = lines, plain = o.str("plain"),
                message = o.str("reason"),
            )
        }
    }
}

// ======================================================================== «Каталоги»

data class CatCrumb(val id: String, val title: String)
data class CatFolder(
    val id: String, val title: String, val local: Boolean,
    /** Волна Deezer Flow: нажатие запускает её сразу (первый слот), список слотов не открывается. */
    val waveId: String = "", val waveUrl: String = "", val waveTrail: String = "",
) {
    val isWave: Boolean get() = waveId.isNotBlank()
}
data class CatTrack(
    val id: String, val title: String, val artist: String, val full: String,
    val cover: String, val url: String, val idx: Int,
)

/** Открытый редактор тегов одного локального трека: ключи полей в порядке показа, подписи и текущие значения. */
data class TagEdit(
    val track: CatTrack,
    val keys: List<String>,
    val labels: Map<String, String>,
    val values: Map<String, String>,
)

data class CatPage(
    val id: String,
    val title: String,
    val root: Boolean,
    val parentId: String,
    val parentTitle: String,
    val chain: List<CatCrumb>,
    val trail: String,
    val start: Int,
    val total: Int,
    val count: Int,
    val folders: List<CatFolder>,
    val tracks: List<CatTrack>,
    /** Папка локальных файлов: в вебе тут доступно редактирование тегов. */
    val editable: Boolean = false,
    /** Папка локальных файлов: тут доступна кнопка «Плейлист» (создание/правка локальных плейлистов). */
    val localDir: Boolean = false,
) {
    /** Сколько элементов уже загружено (следующая страница начинается отсюда). */
    val next: Int get() = start + count
    val hasMore: Boolean get() = next < total

    fun plus(more: CatPage) = copy(
        count = count + more.count,
        folders = folders + more.folders,
        tracks = tracks + more.tracks,
    )

    companion object {
        fun fromJson(o: JSONObject): CatPage {
            val par = o.optJSONObject("parent")
            return CatPage(
                id = o.str("id"), title = o.str("title"), root = o.optBoolean("root"),
                parentId = par?.str("id") ?: "", parentTitle = par?.str("title") ?: "",
                chain = o.optJSONArray("chain").mapObjects { CatCrumb(it.str("id"), it.str("title")) },
                trail = o.str("trail"),
                start = o.optInt("start"), total = o.optInt("total"), count = o.optInt("count"),
                editable = o.optBoolean("editable"),
                localDir = o.optBoolean("local_dir"),
                folders = o.optJSONArray("folders").mapObjects {
                    CatFolder(
                        it.str("id"), it.str("title"), it.optBoolean("local"),
                        waveId = it.str("wave_id"), waveUrl = it.str("wave_url"), waveTrail = it.str("wave_trail"),
                    )
                },
                tracks = o.optJSONArray("tracks").mapObjects {
                    CatTrack(
                        id = it.str("id"), title = it.str("title"), artist = it.str("artist"), full = it.str("full"),
                        cover = it.str("cover"), url = it.str("url"), idx = it.optInt("idx"),
                    )
                },
            )
        }
    }
}

// ======================================================================== радио: ротация и каталог vTuner

data class RadioTrack(val t: Long, val artist: String, val title: String)
data class RadioNow(val ok: Boolean, val station: String, val live: String, val tracks: List<RadioTrack>, val message: String) {
    companion object {
        fun fromJson(o: JSONObject) = RadioNow(
            ok = o.optBoolean("ok"), station = o.str("station"), live = o.str("live"),
            tracks = o.optJSONArray("tracks").mapObjects { RadioTrack(it.optLong("t"), it.str("artist"), it.str("title")) },
            message = o.str("reason").ifBlank { o.str("error") },
        )
    }
}

/** Одна ступень каталога vTuner: [by] — раздел (Format / Location / Language), [path] — путь внутри него. */
data class VtNode(val by: String, val path: String, val title: String)
data class VtFolder(val path: String, val title: String)
data class VtStation(val id: String, val k: String, val name: String, val bitrate: Int)
data class VtLevel(val folders: List<VtFolder>, val stations: List<VtStation>) {
    companion object {
        fun fromJson(o: JSONObject) = VtLevel(
            folders = o.optJSONArray("folders").mapObjects { VtFolder(it.str("path"), it.str("title")) },
            stations = o.optJSONArray("stations").mapObjects { VtStation(it.str("id"), it.str("k"), it.str("name"), it.optInt("bitrate")) },
        )
    }
}

data class FavPlaylist(val id: String, val title: String, val count: Int)

// ======================================================================== режимы звука

data class ModeItem(val id: String, val text: String)
data class ModesData(val current: String, val name: String, val modes: List<ModeItem>) {
    companion object {
        fun fromJson(o: JSONObject) = ModesData(
            current = o.str("current"), name = o.str("name"),
            modes = o.optJSONArray("modes").mapObjects { ModeItem(it.str("id"), it.str("text")) },
        )
    }
}
