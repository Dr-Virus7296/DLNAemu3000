package ru.dlnaemu.remote.play

import android.content.ComponentName
import android.content.Context
import android.media.AudioManager
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.core.content.ContextCompat
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.Player
import androidx.media3.session.MediaController
import androidx.media3.session.SessionToken
import com.google.common.util.concurrent.ListenableFuture
import org.json.JSONObject
import ru.dlnaemu.remote.data.NowState
import ru.dlnaemu.remote.data.QueueData
import ru.dlnaemu.remote.data.QueueItem

/**
 * Плеер телефона глазами приложения: подключается к PlaybackService (MediaController) и показывает его
 * состояние в том же виде, что и состояние ресивера (NowState) — поэтому экраны приложения не меняются:
 * «Сейчас играет», мини-плеер, громкость, «Далее» работают одинаково для ресивера и для телефона.
 * Все вызовы — с главного потока.
 */
class PhonePlayer(private val ctx: Context, private val onState: (NowState) -> Unit) {
    private var controller: MediaController? = null
    private var future: ListenableFuture<MediaController>? = null
    private val pending = ArrayList<(MediaController) -> Unit>()
    private val audio = ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private val main = Handler(Looper.getMainLooper())
    private var sleepAt = 0L
    private val sleepTask = Runnable { controller?.pause() }

    /** Название очереди (альбом, плейлист радио) — «Источник» на экране. */
    var queueTitle: String = ""
        private set

    private val listener = object : Player.Listener {
        override fun onEvents(player: Player, events: Player.Events) = publish()
    }

    val isConnected: Boolean get() = controller != null

    fun connect() {
        if (future != null) return
        val token = SessionToken(ctx, ComponentName(ctx, PlaybackService::class.java))
        val f = MediaController.Builder(ctx, token).buildAsync()
        future = f
        f.addListener({
            try {
                val c = f.get()
                controller = c
                c.addListener(listener)
                val todo = ArrayList(pending)
                pending.clear()
                todo.forEach { it(c) }
                publish()
            } catch (_: Exception) {
                future = null
            }
        }, ContextCompat.getMainExecutor(ctx))
    }

    private fun withC(block: (MediaController) -> Unit) {
        val c = controller
        if (c != null) block(c) else {
            pending.add(block)
            connect()
        }
    }

    fun release() {
        controller?.removeListener(listener)
        future?.let { MediaController.releaseFuture(it) }
        future = null
        controller = null
    }

    // ------------------------------------------------------------------ очередь

    /**
     * Ответ /app/v1/local/resolve → очередь плеера. [streamUrl] превращает путь /stream/… в адрес на сервере,
     * [coverUrl] — обложку в доступный телефону адрес.
     */
    fun load(j: JSONObject, streamUrl: (String) -> String, coverUrl: (String) -> String) {
        val arr = j.optJSONArray("items") ?: return
        val items = ArrayList<MediaItem>()
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val path = o.optString("stream")
            if (path.isBlank()) continue
            val live = o.optBoolean("live")
            val title = o.optString("title")
            val rawCover = o.optString("cover")
            val extras = Bundle().apply {
                putString("title", title)
                putString("artist", o.optString("artist"))
                putString("album", o.optString("album"))
                putString("cover", rawCover)
                putString("site", o.optString("site"))
                putString("tid", o.optString("tid"))
                putBoolean("live", live)
                putInt("dur", o.optInt("duration"))
            }
            val md = MediaMetadata.Builder().setExtras(extras)
                .setTitle(title).setArtist(o.optString("artist")).setAlbumTitle(o.optString("album"))
            if (rawCover.isNotBlank()) md.setArtworkUri(Uri.parse(coverUrl(rawCover)))
            items.add(MediaItem.Builder().setMediaId(path).setUri(streamUrl(path)).setMediaMetadata(md.build()).build())
        }
        if (items.isEmpty()) return
        queueTitle = j.optString("title")
        val start = j.optInt("index").coerceIn(0, items.size - 1)
        withC { c ->
            c.setMediaItems(items, start, 0L)
            c.prepare()
            c.play()
        }
    }

    fun queue(): QueueData? {
        val c = controller ?: return null
        val n = c.mediaItemCount
        if (n == 0) return null
        val cur = c.currentMediaItemIndex
        val list = (0 until n).map { i ->
            val e = c.getMediaItemAt(i).mediaMetadata.extras
            QueueItem(
                key = i.toString(), title = e?.getString("title").orEmpty(), artist = e?.getString("artist").orEmpty(),
                album = e?.getString("album").orEmpty(), duration = e?.getInt("dur") ?: 0,
                cover = e?.getString("cover").orEmpty(), current = i == cur, playable = true,
            )
        }
        return QueueData(title = queueTitle, index = cur, total = n, items = list)
    }

    fun playIndex(i: Int) = withC { c ->
        if (i in 0 until c.mediaItemCount) {
            c.seekTo(i, 0L)
            c.play()
        }
    }

    // ------------------------------------------------------------------ команды (как у ресивера)

    fun cmd(name: String, arg: String?) = withC { c ->
        when (name) {
            "play" -> c.play()
            "pause" -> c.pause()
            "stop", "power_off", "power_toggle" -> {
                c.stop()
                c.clearMediaItems()
            }
            "next" -> if (c.hasNextMediaItem()) c.seekToNextMediaItem()
            "prev" -> if (c.currentPosition > 3000) c.seekTo(0L) else c.seekToPreviousMediaItem()
            "seek" -> arg?.toLongOrNull()?.let { c.seekTo(it * 1000L) }
            "shuffle" -> c.shuffleModeEnabled = !c.shuffleModeEnabled
            "repeat" -> c.repeatMode = when (c.repeatMode) {
                Player.REPEAT_MODE_OFF -> Player.REPEAT_MODE_ALL
                Player.REPEAT_MODE_ALL -> Player.REPEAT_MODE_ONE
                else -> Player.REPEAT_MODE_OFF
            }
            "vol_up" -> audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_RAISE, 0)
            "vol_down" -> audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_LOWER, 0)
            "vol_set" -> arg?.toIntOrNull()?.let {
                audio.setStreamVolume(AudioManager.STREAM_MUSIC, it.coerceIn(0, audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)), 0)
            }
            "mute" -> c.volume = 0f
            "unmute" -> c.volume = 1f
            "mute_toggle" -> c.volume = if (c.volume > 0f) 0f else 1f
            "sleep" -> {
                main.removeCallbacks(sleepTask)
                val m = arg?.toIntOrNull() ?: 0
                sleepAt = if (m > 0) SystemClock.elapsedRealtime() + m * 60_000L else 0L
                if (m > 0) main.postDelayed(sleepTask, m * 60_000L)
            }
            else -> Unit                         // режимы звука, входы — у телефона их нет
        }
        publish()
    }

    fun togglePlay() = withC { c -> if (c.isPlaying || c.playWhenReady) c.pause() else c.play() }

    // ------------------------------------------------------------------ состояние

    fun publish() {
        val c = controller
        val now = SystemClock.elapsedRealtime()
        val vol = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
        val vmax = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC).coerceAtLeast(1)
        if (c == null || c.mediaItemCount == 0 || c.currentMediaItem == null) {
            onState(
                NowState(
                    online = true, connecting = false, host = "phone", model = "Телефон", source = "Телефон",
                    volume = vol, volumeMax = vmax, brand = "phone", canModes = false, canSeek = false, recvAt = now,
                )
            )
            return
        }
        val e = c.currentMediaItem?.mediaMetadata?.extras
        val live = e?.getBoolean("live") ?: c.isCurrentMediaItemLive
        val title = e?.getString("title").orEmpty()
        val artist = e?.getString("artist").orEmpty()
        val album = e?.getString("album").orEmpty()
        val dur = c.duration.takeIf { it != C.TIME_UNSET && it > 0 }?.let { (it / 1000).toInt() } ?: e?.getInt("dur")?.takeIf { it > 0 }
        onState(
            NowState(
                online = true, connecting = false, standby = false, host = "phone", model = "Телефон",
                title = title, artist = artist, album = album, cover = e?.getString("cover").orEmpty(),
                source = queueTitle.ifBlank { "Телефон" },
                playing = c.isPlaying || (c.playWhenReady && c.playbackState == Player.STATE_BUFFERING),
                stream = live, pos = (c.currentPosition / 1000).toInt(), dur = if (live) null else dur, posAge = 0.0,
                volume = vol, volumeMax = vmax, volumeUnit = 1.0, volumeStep = 1,
                mute = c.volume <= 0f,
                repeat = when (c.repeatMode) {
                    Player.REPEAT_MODE_ONE -> "1"
                    Player.REPEAT_MODE_ALL -> "all"
                    else -> "-"
                },
                shuffle = if (c.shuffleModeEnabled) "on" else "-",
                brand = "phone", canModes = false, canSeek = !live, canShuffleRepeat = true, hasMetadata = true,
                site = e?.getString("site").orEmpty(), tid = e?.getString("tid").orEmpty(),
                recvAt = now,
            )
        )
    }
}
