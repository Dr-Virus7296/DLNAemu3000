package ru.dlnaemu.remote.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.basicMarquee
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material.icons.rounded.BookmarkAdd
import androidx.compose.material.icons.rounded.Bedtime
import androidx.compose.material.icons.rounded.Download
import ru.dlnaemu.remote.data.DlTarget
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Search
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Remove
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.input.pointer.pointerInput
import kotlin.math.atan2
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChevronLeft
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.PowerSettingsNew
import androidx.compose.material.icons.rounded.Repeat
import androidx.compose.material.icons.rounded.RepeatOne
import androidx.compose.material.icons.rounded.Shuffle
import androidx.compose.material.icons.rounded.SkipNext
import androidx.compose.material.icons.rounded.SkipPrevious
import androidx.compose.material.icons.rounded.VolumeOff
import androidx.compose.material.icons.rounded.VolumeUp
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import ru.dlnaemu.remote.R
import ru.dlnaemu.remote.RemoteViewModel
import ru.dlnaemu.remote.RemoteViewModel.Conn
import ru.dlnaemu.remote.data.NowState
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

private fun mmss(sec: Float): String {
    val s = sec.toInt().coerceAtLeast(0)
    return "%d:%02d".format(s / 60, s % 60)
}

@Composable
fun NowPlayingScreen(vm: RemoteViewModel, onOpenSettings: () -> Unit) {
    val s by vm.now.collectAsStateWithLifecycle()
    val conn by vm.conn.collectAsStateWithLifecycle()
    val dev by vm.device.collectAsStateWithLifecycle()
    val nowMs by rememberNowMs(s.isPlaying)

    Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp)) {
        ScreenHeader(stringResource(R.string.now_playing)) {
            if (conn == Conn.ONLINE && s.online && dev == RemoteViewModel.Device.RX) {
                SquareBtn(
                    Icons.Rounded.PowerSettingsNew, stringResource(R.string.power), { vm.togglePower() },
                    size = 52.dp, tint = if (s.standby) Pal.dim else Pal.green,
                )
            }
        }

        // ---- где играть: ресивер или этот телефон ----
        DeviceSwitch(vm)
        Spacer(Modifier.height(14.dp))

        // ---- обложка ----
        Cover(
            s.cover, s.title.ifBlank { s.source }, Modifier.fillMaxWidth().aspectRatio(1f),
            radio = !s.hasTrack, corner = 28.dp, big = true,
        )
        Spacer(Modifier.height(20.dp))

        when {
            conn == Conn.NONE -> Hint(stringResource(R.string.not_configured), stringResource(R.string.open_settings), onOpenSettings)
            conn != Conn.ONLINE -> Hint(stringResource(R.string.connecting), stringResource(R.string.open_settings), onOpenSettings)
            dev == RemoteViewModel.Device.PHONE && s.title.isBlank() -> Hint(stringResource(R.string.phone_pick_music), null, {})
            !s.online -> Hint(stringResource(R.string.receiver_offline), null, {})
            s.standby -> Hint(stringResource(R.string.receiver_standby), stringResource(R.string.power_on)) { vm.togglePower() }
            s.otherInput -> Hint(stringResource(R.string.external_input, s.title), null, {})
            else -> {
                // ---- название (у скина с LCD — на чёрной вставке, как дисплей Winamp) ----
                val lcd = Skin.cur.lcdTitles
                Column(Modifier.fillMaxWidth().lcdPanel().padding(horizontal = if (lcd) 12.dp else 0.dp, vertical = if (lcd) 10.dp else 0.dp)) {
                    Text(
                        lcdText(s.title), color = skinTitleColor, fontSize = if (lcd) 20.sp else 24.sp, fontWeight = FontWeight.Bold,
                        maxLines = 2, overflow = TextOverflow.Ellipsis, style = lcdStyle(),
                    )
                    val sub = listOf(s.artist, s.album).filter { it.isNotBlank() }.joinToString(" · ")
                    if (sub.isNotBlank()) Text(sub, color = if (lcd) Pal.text else Pal.dim, fontSize = if (lcd) 14.sp else 16.sp, maxLines = 2, overflow = TextOverflow.Ellipsis, style = lcdStyle().copy(shadow = null))
                    val meta = listOf(s.year, s.quality).filter { it.isNotBlank() }.joinToString("  ·  ")
                    if (meta.isNotBlank()) {
                        Spacer(Modifier.height(6.dp))
                        Text(meta, color = if (lcd) skinSubColor else Pal.green, fontSize = 12.sp, fontWeight = FontWeight.Medium, style = lcdStyle().copy(shadow = null))
                    }
                }
                // трек площадки найден среди локальных файлов и играет оттуда (или это сам локальный файл)
                if (s.local.isNotBlank()) {
                    Spacer(Modifier.height(8.dp))
                    val lshape = skinShape(10)
                    Text(
                        stringResource(if (s.local == "match") R.string.local_match else R.string.local_file) +
                            (if (s.localName.isNotBlank() && s.local == "match") " · ${s.localName}" else ""),
                        color = Pal.text, fontSize = 12.sp, fontWeight = FontWeight.Medium, maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.clip(lshape).background(Pal.greenDark).skinBorder(1.dp, Pal.stroke, lshape)
                            .padding(horizontal = 10.dp, vertical = 5.dp),
                    )
                }
                Spacer(Modifier.height(14.dp))

                // ---- полоса времени ----
                val dur = s.dur
                if (!s.stream && dur != null && dur > 0) {
                    val pos = s.position(nowMs) ?: 0f
                    var drag by remember { mutableStateOf<Float?>(null) }
                    val shown = drag ?: pos
                    Slider(
                        value = shown.coerceIn(0f, dur.toFloat()),
                        onValueChange = { drag = it },
                        onValueChangeFinished = { drag?.let { vm.seekTo(it.toInt()) }; drag = null },
                        valueRange = 0f..dur.toFloat(),
                        enabled = s.canSeek,
                        colors = sliderColors(),
                    )
                    Row(Modifier.fillMaxWidth()) {
                        Text(mmss(shown), color = if (lcd) skinTitleColor else Pal.dim, fontSize = 12.sp, modifier = Modifier.weight(1f), style = lcdStyle())
                        Text(mmss(dur.toFloat()), color = if (lcd) skinSubColor else Pal.dim, fontSize = 12.sp, style = lcdStyle().copy(shadow = null))
                    }
                } else {
                    Text(stringResource(R.string.live), color = Pal.dim, fontSize = 12.sp, fontWeight = FontWeight.Medium, letterSpacing = 1.2.sp)
                }
                Spacer(Modifier.height(10.dp))

                // ---- кнопки ----
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                    if (s.canShuffleRepeat) {
                        IconButton(onClick = { vm.toggleShuffle() }, modifier = Modifier.chromeKey(s.shuffleOn)) {
                            Icon(Icons.Rounded.Shuffle, stringResource(R.string.shuffle), tint = if (s.shuffleOn) Pal.green else Pal.dim)
                        }
                    } else Spacer(Modifier.size(48.dp))
                    IconButton(onClick = { vm.prev() }, modifier = Modifier.size(56.dp).chromeKey()) {
                        Icon(Icons.Rounded.SkipPrevious, stringResource(R.string.prev), tint = Pal.text, modifier = Modifier.size(36.dp))
                    }
                    PlayCircle(s.isPlaying, { vm.togglePlay() }, size = 76.dp)
                    IconButton(onClick = { vm.next() }, modifier = Modifier.size(56.dp).chromeKey()) {
                        Icon(Icons.Rounded.SkipNext, stringResource(R.string.next), tint = Pal.text, modifier = Modifier.size(36.dp))
                    }
                    if (s.canShuffleRepeat) {
                        IconButton(onClick = { vm.toggleRepeat() }, modifier = Modifier.chromeKey(s.repeatOn)) {
                            Icon(
                                if (s.repeat == "1") Icons.Rounded.RepeatOne else Icons.Rounded.Repeat,
                                stringResource(R.string.repeat), tint = if (s.repeatOn) Pal.green else Pal.dim,
                            )
                        }
                    } else Spacer(Modifier.size(48.dp))
                }
                // ---- 💾 Дослушать (у ресивера; луна сна и шестерёнка — в карточке громкости) ----
                val canSave = dev == RemoteViewModel.Device.RX && !s.stream && s.site.isNotBlank() && s.tid.isNotBlank() &&
                    s.local != "file" && !Regex("flow|wave", RegexOption.IGNORE_CASE).containsMatchIn(s.tid)
                if (dev == RemoteViewModel.Device.RX && s.online && !s.standby && canSave) {
                    Spacer(Modifier.height(12.dp))
                    SaveToContinueBtn(vm, Modifier.fillMaxWidth())
                }
                // ---- скачать: на телефон или в хранилище сервера (если оно задано в настройках сервера) ----
                if (s.canDownload) {
                    val dlBusy by vm.dlBusy.collectAsStateWithLifecycle()
                    Spacer(Modifier.height(12.dp))
                    val dshape = skinShape(14)
                    Row(
                        Modifier.fillMaxWidth().clip(dshape).background(Pal.card).skinBorder(1.dp, Pal.stroke, dshape)
                            .clickable { vm.askDownload(DlTarget(site = s.site, id = s.tid, artist = s.artist, title = s.title, album = s.album)) }
                            .padding(horizontal = 16.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.Center,
                    ) {
                        if (dlBusy > 0) CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                        else Icon(Icons.Rounded.Download, null, tint = Pal.text, modifier = Modifier.size(22.dp))
                        Spacer(Modifier.width(10.dp))
                        Text(stringResource(R.string.dl_button), color = Pal.text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                    }
                }
                // ---- мини-поиск: только на площадке, откуда играет трек (как в вебе на «Воспроизведении») ----
                if (s.hasTrack && !s.stream) {
                    Spacer(Modifier.height(18.dp))
                    MiniSearch(vm, s)
                }
            }
        }

        // ---- громкость и режимы: доступны, пока ресивер включён ----
        if (conn == Conn.ONLINE && s.online && !s.standby) {
            Spacer(Modifier.height(22.dp))
            val rxSel by vm.rxBrand.collectAsStateWithLifecycle()
            val brandPath = "/" + rxSel.ifBlank {
                when (s.brand.lowercase()) {
                    "yamaha" -> "yamaha"; "pioneer" -> "pioneer"; "denon", "marantz" -> "denon"; else -> "onkyo"
                }
            }
            VolumeCard(
                vm, s.volume, s.volumeStep, s.volumeUnit, s.mute == true,
                canSleep = s.canSleep,
                onGear = { vm.openWeb(brandPath); onOpenSettings() },
            )
            if (s.canModes) {
                Spacer(Modifier.height(14.dp))
                ListeningCard(vm, s.listeningName)
            }
        }

        // ---- вкладки: текст песни / ротация радио / о музыке ----
        if (s.hasTrack) {
            Spacer(Modifier.height(22.dp))
            var tabIx by rememberSaveable { mutableStateOf(0) }
            // «Ротация» — только у радио на ресивере; на телефоне радио нет
            val rotation = s.stream && dev == RemoteViewModel.Device.RX
            val first = stringResource(if (rotation) R.string.tab_rotation else R.string.tab_lyrics)
            val labels = listOf(first, stringResource(R.string.tab_about))
            SegTabs(labels, tabIx.coerceIn(0, 1), { tabIx = it })
            Spacer(Modifier.height(12.dp))
            if (tabIx == 1) {
                AboutPanel(s)
            } else if (rotation) {
                RotationPanel(vm, s)
            } else {
                LyricsPanel(vm, s, nowMs)
            }
        }
        Spacer(Modifier.height(28.dp))
    }
}

private val hhmm: DateTimeFormatter = DateTimeFormatter.ofPattern("HH:mm")

@Composable
private fun PanelBox(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    val shape = skinShape(20)
    Box(modifier.fillMaxWidth().clip(shape).background(Pal.card).skinBorder(1.dp, Pal.stroke, shape)) { content() }
}

@Composable
private fun PanelMessage(text: String) {
    Box(Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) {
        Text(text, color = Pal.dim, fontSize = 15.sp, textAlign = TextAlign.Center)
    }
}

/** Текст песни. С таймкодами — «караоке»: текущая строка подсвечена, список едет сам, нажатие по строке — перемотка. */
@Composable
private fun LyricsPanel(vm: RemoteViewModel, s: NowState, nowMs: Long) {
    val lyr by vm.lyrics.collectAsStateWithLifecycle()
    val loading by vm.lyricsLoading.collectAsStateWithLifecycle()
    LaunchedEffect(s.title, s.artist, s.album, s.dur, s.stream) { vm.loadLyrics(s) }

    val l = lyr
    PanelBox {
        when {
            loading -> PanelMessage(stringResource(R.string.lyrics_loading))
            l == null -> PanelMessage(stringResource(R.string.lyrics_loading))
            !l.found -> PanelMessage(l.message.ifBlank { stringResource(R.string.lyrics_none) })
            l.instrumental -> PanelMessage(stringResource(R.string.lyrics_instrumental))
            l.synced.isNotEmpty() && s.pos != null -> SyncedLyrics(vm, s, nowMs, l.synced, l.source)
            else -> PlainLyrics(l.plain.ifBlank { l.synced.joinToString("\n") { it.text } }, l.source)
        }
    }
}

@Composable
private fun SyncedLyrics(vm: RemoteViewModel, s: NowState, nowMs: Long, lines: List<ru.dlnaemu.remote.data.LyricLine>, source: String) {
    var off by remember(s.title, s.artist) { mutableStateOf(0f) }
    val state = rememberLazyListState()
    val t = (s.position(nowMs) ?: 0f) + off
    val idx = lines.indexOfLast { it.t <= t }

    LaunchedEffect(idx) {
        if (idx >= 0 && !state.isScrollInProgress) state.animateScrollToItem((idx - 2).coerceAtLeast(0))
    }
    Column(Modifier.fillMaxWidth()) {
        LazyColumn(state = state, modifier = Modifier.fillMaxWidth().height(360.dp), contentPadding = PaddingValues(horizontal = 18.dp, vertical = 14.dp)) {
            itemsIndexed(lines) { i, ln ->
                val active = i == idx
                Text(
                    if (ln.text.isBlank()) "♪" else ln.text,
                    color = if (active) Pal.green else if (i < idx) Pal.dim.copy(alpha = 0.55f) else Pal.dim,
                    fontSize = 20.sp,
                    lineHeight = 27.sp,
                    fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(skinShape(10))
                        .clickable(enabled = s.canSeek) { vm.seekTo(ln.t.toInt()) }
                        .padding(vertical = 6.dp),
                )
            }
        }
        Row(
            Modifier.fillMaxWidth().background(Pal.card2).padding(horizontal = 12.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(stringResource(R.string.lyrics_source, source), color = Pal.dim, fontSize = 11.sp, modifier = Modifier.weight(1f))
            IconButton(onClick = { off = Math.round((off - 0.5f) * 10f) / 10f }, modifier = Modifier.size(34.dp)) {
                Icon(Icons.Rounded.ChevronLeft, null, tint = Pal.text)
            }
            Text("%.1f".format(off), color = Pal.text, fontSize = 12.sp, textAlign = TextAlign.Center, modifier = Modifier.width(40.dp))
            IconButton(onClick = { off = Math.round((off + 0.5f) * 10f) / 10f }, modifier = Modifier.size(34.dp)) {
                Icon(Icons.Rounded.ChevronRight, null, tint = Pal.text)
            }
        }
    }
}

@Composable
private fun PlainLyrics(text: String, source: String) {
    val rows = text.split("\n")
    Column(Modifier.fillMaxWidth()) {
        LazyColumn(Modifier.fillMaxWidth().height(360.dp), contentPadding = PaddingValues(horizontal = 18.dp, vertical = 14.dp)) {
            itemsIndexed(rows) { _, r ->
                Text(r.ifBlank { " " }, color = Pal.text, fontSize = 17.sp, lineHeight = 24.sp)
            }
        }
        Row(Modifier.fillMaxWidth().background(Pal.card2).padding(horizontal = 14.dp, vertical = 8.dp)) {
            Text(
                stringResource(R.string.lyrics_source, source) + " · " + stringResource(R.string.lyrics_no_sync),
                color = Pal.dim, fontSize = 11.sp,
            )
        }
    }
}

/** «О музыке»: всё, что сейчас известно о треке и ресивере. */
@Composable
private fun AboutPanel(s: NowState) {
    val dur = s.dur
    val rows = listOf(
        stringResource(R.string.about_title) to s.title,
        stringResource(R.string.about_artist) to s.artist,
        stringResource(R.string.about_album) to s.album,
        stringResource(R.string.about_year) to s.year,
        stringResource(R.string.about_format) to s.quality,
        stringResource(R.string.about_duration) to (if (!s.stream && dur != null && dur > 0) mmss(dur.toFloat()) else ""),
        stringResource(R.string.about_source) to s.source,
        stringResource(R.string.about_receiver) to listOf(s.model, s.host).filter { it.isNotBlank() }.joinToString(" · "),
        stringResource(R.string.about_state) to when (s.playing) {
            true -> stringResource(R.string.state_playing)
            false -> stringResource(R.string.state_paused)
            null -> ""
        },
    ).filter { it.second.isNotBlank() }
    PanelBox {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp)) {
            rows.forEach { (k, v) ->
                Row(Modifier.fillMaxWidth().padding(vertical = 7.dp), verticalAlignment = Alignment.Top) {
                    Text(k, color = Pal.dim, fontSize = 14.sp, modifier = Modifier.width(112.dp))
                    Text(v, color = Pal.text, fontSize = 14.sp, modifier = Modifier.weight(1f))
                }
            }
        }
    }
}

/** Радио: что звучит сейчас и что играло раньше на этой станции (тот же список, что «Ротация радио» в вебе). */
@Composable
private fun RotationPanel(vm: RemoteViewModel, s: NowState) {
    val rn by vm.radioNow.collectAsStateWithLifecycle()
    LaunchedEffect(s.title, s.artist) {
        vm.loadRadioNow()
        kotlinx.coroutines.delay(2500)
        vm.loadRadioNow()
    }
    val r = rn
    PanelBox {
        if (r == null) {
            PanelMessage(stringResource(R.string.lyrics_loading))
        } else if (!r.ok) {
            PanelMessage(r.message.ifBlank { stringResource(R.string.history_empty) })
        } else {
            Column(Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
                if (r.station.isNotBlank()) {
                    Text(r.station, color = Pal.dim, fontSize = 12.sp, fontWeight = FontWeight.Medium, letterSpacing = 1.2.sp, modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp))
                }
                if (r.live.isNotBlank()) {
                    RotationRow(stringResource(R.string.now_on_air), r.live, true)
                }
                val zone = ZoneId.systemDefault()
                var skipped = false
                r.tracks.forEach { tr ->
                    val name = if (tr.artist.isNotBlank()) tr.artist + " — " + tr.title else tr.title
                    if (!skipped && r.live.isNotBlank() && (name == r.live || tr.title == r.live)) {
                        skipped = true
                    } else {
                        skipped = true
                        RotationRow(Instant.ofEpochSecond(tr.t).atZone(zone).toLocalTime().format(hhmm), name, false)
                    }
                }
                if (r.live.isBlank() && r.tracks.isEmpty()) PanelMessage(stringResource(R.string.history_empty))
            }
        }
    }
}

@Composable
private fun RotationRow(time: String, name: String, live: Boolean) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 7.dp), verticalAlignment = Alignment.Top) {
        Text(time, color = if (live) Pal.green else Pal.dim, fontSize = 13.sp, fontWeight = if (live) FontWeight.SemiBold else FontWeight.Normal, modifier = Modifier.width(64.dp))
        Text(name, color = if (live) Pal.green else Pal.text, fontSize = 15.sp, fontWeight = if (live) FontWeight.SemiBold else FontWeight.Normal, modifier = Modifier.weight(1f))
    }
}

@Composable
private fun SleepCard(vm: RemoteViewModel) {
    val shape = skinShape(20)
    Column(Modifier.fillMaxWidth().clip(shape).background(Pal.card).skinBorder(1.dp, Pal.stroke, shape).padding(14.dp)) {
        Text(stringResource(R.string.sleep_timer), color = Pal.dim, fontSize = 12.sp, fontWeight = FontWeight.Medium, letterSpacing = 1.2.sp)
        Spacer(Modifier.height(10.dp))
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf(0, 15, 30, 60, 90).forEach { m ->
                Box(
                    Modifier
                        .weight(1f)
                        .height(40.dp)
                        .clip(skinShape(12))
                        .background(Pal.card2)
                        .clickable { vm.sleepTimer(m) },
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        if (m == 0) stringResource(R.string.off) else m.toString(),
                        color = if (m == 0) Pal.dim else Pal.text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
                    )
                }
            }
        }
    }
}

@Composable
private fun sliderColors() = SliderDefaults.colors(
    thumbColor = Pal.green,
    activeTrackColor = Pal.green,
    inactiveTrackColor = Pal.stroke,
    disabledThumbColor = Pal.green.copy(alpha = 0.6f),
    disabledActiveTrackColor = Pal.green.copy(alpha = 0.6f),
    disabledInactiveTrackColor = Pal.stroke,
)

@Composable
private fun Hint(text: String, action: String?, onAction: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(vertical = 8.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Text(text, color = Pal.dim, fontSize = 16.sp, textAlign = TextAlign.Center)
        if (action != null) {
            Spacer(Modifier.height(14.dp))
            Box(
                Modifier.clip(skinShape(14)).skinPrimary().clickable(onClick = onAction).padding(horizontal = 22.dp, vertical = 12.dp),
            ) { Text(action, color = Pal.onGreen, fontWeight = FontWeight.SemiBold) }
        }
    }
}

@Composable
private fun VolumeCard(
    vm: RemoteViewModel, volume: Int?, step: Int, unit: Double, muted: Boolean,
    canSleep: Boolean = false, onGear: (() -> Unit)? = null,
) {
    val shape = skinShape(20)
    val vol = volume ?: 0
    Column(
        Modifier.fillMaxWidth().clip(shape).background(Pal.card).skinBorder(1.dp, Pal.stroke, shape).padding(14.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceEvenly) {
            RoundBtn(Icons.Rounded.Remove, stringResource(R.string.vol_down)) { vm.volStep(-1) }
            VolumeKnob(vol, step, unit, muted) { vm.setVolume(it) }
            RoundBtn(Icons.Rounded.Add, stringResource(R.string.vol_up)) { vm.volStep(1) }
        }
        Spacer(Modifier.height(12.dp))
        // «Без звука» → 🌙 таймер сна → ⚙ настройки этого ресивера
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Row(
                Modifier
                    .weight(1f)
                    .height(46.dp)
                    .clip(skinShape(14))
                    .background(if (muted) Pal.greenDark else Pal.card2)
                    .clickable { vm.toggleMute() },
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.Center,
            ) {
                Icon(if (muted) Icons.Rounded.VolumeOff else Icons.Rounded.VolumeUp, null, tint = if (muted) Pal.green else Pal.text)
                Spacer(Modifier.width(10.dp))
                Text(
                    stringResource(if (muted) R.string.mute_off else R.string.mute_on),
                    color = if (muted) Pal.green else Pal.text, fontSize = 15.sp, fontWeight = FontWeight.SemiBold,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
            if (canSleep) {
                Spacer(Modifier.width(8.dp))
                SleepMoon(vm)
            }
            if (onGear != null) {
                Spacer(Modifier.width(8.dp))
                val gs = skinShape(14)
                Box(
                    Modifier.size(46.dp).clip(gs).background(Pal.card2).clickable(onClick = onGear),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.Rounded.Settings, stringResource(R.string.rx_settings), tint = Pal.text, modifier = Modifier.size(22.dp))
                }
            }
        }
    }
}

@Composable
private fun RoundBtn(icon: androidx.compose.ui.graphics.vector.ImageVector, desc: String, onClick: () -> Unit) {
    Box(
        Modifier.size(52.dp).clip(skinShape(26)).background(Pal.card2).clickable(onClick = onClick),
        contentAlignment = Alignment.Center,
    ) { Icon(icon, desc, tint = Pal.text) }
}

/**
 * Бесконечная крутилка громкости: ведёшь пальцем по кругу — по часовой громче, против — тише. Крутить можно сколько
 * угодно оборотов (без упора); сверху значение не ограничено (выше возможностей ресивера он не поднимется, а показания
 * приложение всё равно берёт с него), снизу — 0. Один щелчок — каждые [DEG_PER_STEP] градусов, на [step] единиц громкости.
 */
@Composable
private fun VolumeKnob(volume: Int, step: Int, unit: Double, muted: Boolean, onSet: (Int) -> Unit) {
    val current by rememberUpdatedState(volume)
    val stepV by rememberUpdatedState(step)
    var angle by remember { mutableStateOf(0f) }     // накопленный угол, ничем не ограничен
    var acc by remember { mutableStateOf(0f) }
    var target by remember { mutableStateOf<Int?>(null) }
    val ring = if (muted) Pal.dim else Pal.green

    Box(
        Modifier
            .size(168.dp)
            .pointerInput(Unit) {
                detectDragGestures(
                    onDragStart = { target = current; acc = 0f },
                    onDragEnd = { target = null },
                    onDragCancel = { target = null },
                ) { change, _ ->
                    val c = Offset(size.width / 2f, size.height / 2f)
                    val a1 = atan2(change.previousPosition.y - c.y, change.previousPosition.x - c.x)
                    val a2 = atan2(change.position.y - c.y, change.position.x - c.x)
                    var d = Math.toDegrees((a2 - a1).toDouble()).toFloat()
                    if (d > 180f) d -= 360f
                    if (d < -180f) d += 360f
                    angle += d
                    acc += d
                    val steps = (acc / DEG_PER_STEP).toInt()
                    if (steps != 0) {
                        acc -= steps * DEG_PER_STEP
                        val nv = ((target ?: current) + steps * stepV).coerceAtLeast(0)
                        if (nv != (target ?: current)) {
                            target = nv
                            onSet(nv)
                        }
                    }
                    change.consume()
                }
            },
        contentAlignment = Alignment.Center,
    ) {
        Canvas(Modifier.fillMaxSize()) {
            val r = size.minDimension / 2f
            drawCircle(Pal.card2, radius = r)
            drawCircle(Pal.stroke, radius = r - 1.dp.toPx(), style = Stroke(2.dp.toPx()))
            rotate(degrees = angle, pivot = center) {
                // риски по кругу и точка-указатель: при вращении видно, что ручка крутится
                for (i in 0 until 24) {
                    val a = Math.toRadians(i * 15.0)
                    val inner = r - 14.dp.toPx()
                    val outer = r - (if (i % 6 == 0) 6.dp.toPx() else 9.dp.toPx())
                    drawLine(
                        Pal.dim.copy(alpha = if (i % 6 == 0) 0.9f else 0.4f),
                        Offset(center.x + (inner * Math.sin(a)).toFloat(), center.y - (inner * Math.cos(a)).toFloat()),
                        Offset(center.x + (outer * Math.sin(a)).toFloat(), center.y - (outer * Math.cos(a)).toFloat()),
                        strokeWidth = 2.dp.toPx(),
                    )
                }
                drawCircle(ring, radius = 6.dp.toPx(), center = Offset(center.x, center.y - (r - 26.dp.toPx())))
            }
            drawCircle(Pal.card, radius = r - 44.dp.toPx())
        }
        Text(
            volumeText(target ?: volume, unit), color = if (muted) Pal.dim else Pal.text,
            fontSize = 34.sp, fontWeight = FontWeight.Bold, textAlign = TextAlign.Center,
        )
    }
}

private const val DEG_PER_STEP = 7f

/** Громкость как на дисплее ресивера: 81 при шкале 0,5 → «40.5», целые — без дробной части. */
private fun volumeText(v: Int, unit: Double): String {
    val x = v * unit
    // при дробной шкале всегда один знак после запятой (30.0, 30.5), чтобы число не «прыгало» между 30 и 30.5
    return if (unit % 1.0 == 0.0) x.toLong().toString() else String.format(java.util.Locale.US, "%.1f", x)
}

@Composable
private fun ListeningCard(vm: RemoteViewModel, current: String) {
    val shape = skinShape(20)
    Column(Modifier.fillMaxWidth().clip(shape).background(Pal.card).skinBorder(1.dp, Pal.stroke, shape).padding(14.dp)) {
        // заголовок «Режим прослушивания» с названием режима убран: он дублировал строку «Режим звука» ниже
        ModeMenu(vm, current)
        Spacer(Modifier.height(10.dp))
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf("movie" to "MOVIE", "music" to "MUSIC", "game" to "GAME", "thx" to "THX").forEach { (g, label) ->
                Box(
                    Modifier
                        .weight(1f)
                        .height(42.dp)
                        .clip(skinShape(12))
                        .background(Pal.card2)
                        .clickable { vm.listenGroup(g) },
                    contentAlignment = Alignment.Center,
                ) { Text(label, color = Pal.text, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, letterSpacing = 0.6.sp) }
            }
        }
    }
}

/** Быстрый выбор режима звука из полного списка ресивера (как в веб-панели). */
@Composable
private fun ModeMenu(vm: RemoteViewModel, current: String) {
    val data by vm.modes.collectAsStateWithLifecycle()
    var open by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { vm.loadModes() }
    val list = data?.modes.orEmpty()
    Box {
        Row(
            Modifier
                .fillMaxWidth()
                .height(46.dp)
                .clip(skinShape(14))
                .background(Pal.card2)
                .clickable(enabled = list.isNotEmpty()) { open = true }
                .padding(horizontal = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                stringResource(R.string.sound_mode), color = Pal.dim, fontSize = 13.sp, modifier = Modifier.weight(1f),
            )
            Text(
                data?.name?.ifBlank { current } ?: current, color = Pal.text, fontSize = 14.sp, fontWeight = FontWeight.Medium,
                maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(2f), textAlign = TextAlign.End,
            )
            Icon(Icons.Rounded.ExpandMore, null, tint = Pal.dim)
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }, containerColor = Pal.card) {
            list.forEach { m ->
                DropdownMenuItem(
                    text = {
                        Text(m.text, color = if (m.id == data?.current) Pal.green else Pal.text, fontSize = 15.sp)
                    },
                    onClick = {
                        open = false
                        vm.setMode(m.id)
                    },
                )
            }
        }
    }
}

/** Мини-поиск по площадке, откуда играет текущий трек (или по локальным файлам); ▶ запускает найденное на ресивере. */
@Composable
private fun MiniSearch(vm: RemoteViewModel, s: NowState) {
    val site by vm.whereSite.collectAsStateWithLifecycle()
    val results by vm.miniResults.collectAsStateWithLifecycle()
    val busy by vm.miniSearching.collectAsStateWithLifecycle()
    val err by vm.miniError.collectAsStateWithLifecycle()
    val launching by vm.launching.collectAsStateWithLifecycle()
    var q by remember(site) { mutableStateOf("") }

    LaunchedEffect(s.title, s.artist) { vm.loadWhere() }
    LaunchedEffect(q, site) {
        kotlinx.coroutines.delay(450)
        vm.miniSearch(q)
    }
    if (site.isBlank()) return

    val name = when (site) {
        "deezer" -> "Deezer"
        "yandex" -> stringResource(R.string.src_yandex)
        "kion" -> stringResource(R.string.src_kion)
        "zvuk" -> stringResource(R.string.src_zvuk)
        "drivemusic" -> "DriveMusic"
        "zaycev" -> "Zaycev.net"
        else -> site
    }
    val shape = skinShape(20)
    Column(Modifier.fillMaxWidth().clip(shape).background(Pal.card).skinBorder(1.dp, Pal.stroke, shape).padding(14.dp)) {
        Text(
            if (site == "files") stringResource(R.string.mini_search_files) else stringResource(R.string.mini_search_on, name),
            color = Pal.dim, fontSize = 12.sp, fontWeight = FontWeight.Medium, letterSpacing = 1.0.sp,
        )
        Spacer(Modifier.height(10.dp))
        OutlinedTextField(
            value = q,
            onValueChange = { q = it },
            singleLine = true,
            placeholder = { Text(stringResource(R.string.search_hint), color = Pal.dim) },
            leadingIcon = { Icon(Icons.Rounded.Search, null, tint = Pal.dim) },
            trailingIcon = {
                if (busy) CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(18.dp))
            },
            colors = OutlinedTextFieldDefaults.colors(
                focusedContainerColor = Pal.card2, unfocusedContainerColor = Pal.card2,
                focusedBorderColor = Pal.green, unfocusedBorderColor = Pal.stroke,
                cursorColor = Pal.green, focusedTextColor = Pal.text, unfocusedTextColor = Pal.text,
            ),
            shape = skinShape(14),
            modifier = Modifier.fillMaxWidth(),
        )
        if (err.isNotBlank()) {
            Text(err, color = Pal.dim, fontSize = 13.sp, modifier = Modifier.padding(top = 10.dp))
        } else if (results.isEmpty() && q.trim().length >= 2 && !busy) {
            Text(stringResource(R.string.nothing_found), color = Pal.dim, fontSize = 13.sp, modifier = Modifier.padding(top = 10.dp))
        }
        if (results.isNotEmpty()) {
            Spacer(Modifier.height(8.dp))
            Column(Modifier.fillMaxWidth().heightIn(max = 320.dp).verticalScroll(rememberScrollState())) {
                results.forEach { h ->
                    val sub = listOf(h.artist, h.album, h.folder).filter { it.isNotBlank() }.joinToString(" · ")
                    Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(h.title, color = Pal.text, fontSize = 15.sp, fontWeight = FontWeight.Medium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            if (sub.isNotBlank()) Text(sub, color = Pal.dim, fontSize = 12.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        }
                        Box(
                            Modifier
                                .padding(start = 10.dp)
                                .size(40.dp)
                                .clip(skinShape(20))
                                .skinPrimary()
                                .clickable { vm.playHit(site, h, q.trim()) },
                            contentAlignment = Alignment.Center,
                        ) {
                            if (launching == "s:${h.id}") {
                                CircularProgressIndicator(color = Pal.onGreen, strokeWidth = 2.dp, modifier = Modifier.size(18.dp))
                            } else {
                                Icon(Icons.Rounded.PlayArrow, null, tint = Pal.onGreen)
                            }
                        }
                    }
                }
            }
        }
    }
}


/** «Где играть»: ресивер или этот телефон. На Android 13+ при первом выборе телефона спрашиваем разрешение
 *  на уведомления — в уведомлении живёт плеер (пауза / следующий трек с экрана блокировки). */
@Composable
fun DeviceSwitch(vm: RemoteViewModel, modifier: Modifier = Modifier) {
    // Вкладки «Воспроизведения»: по одной на каждый ресивер, включённый на сервере, + «Телефон».
    // Выбранная вкладка — это и плеер, и место, куда уходят ▶ из Медиатеки и Поиска.
    val dev by vm.device.collectAsStateWithLifecycle()
    val rxs by vm.receivers.collectAsStateWithLifecycle()
    val sel by vm.rxBrand.collectAsStateWithLifecycle()
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val ask = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.RequestPermission(),
    ) { }
    val rxLabels = if (rxs.isEmpty()) listOf("🔊 " + stringResource(R.string.device_rx)) else rxs.map { "🔊 " + it.label }
    val labels = rxLabels + ("📱 " + stringResource(R.string.device_phone))
    val phoneIx = labels.size - 1
    val cur = if (dev == RemoteViewModel.Device.PHONE) phoneIx else rxs.indexOfFirst { it.id == sel }.coerceAtLeast(0)
    SegTabs(
        labels,
        cur,
        { i ->
            if (i == phoneIx) {
                if (android.os.Build.VERSION.SDK_INT >= 33 &&
                    androidx.core.content.ContextCompat.checkSelfPermission(ctx, android.Manifest.permission.POST_NOTIFICATIONS) !=
                    android.content.pm.PackageManager.PERMISSION_GRANTED
                ) {
                    ask.launch(android.Manifest.permission.POST_NOTIFICATIONS)
                }
                vm.setDevice(RemoteViewModel.Device.PHONE)
            } else if (rxs.isEmpty()) {
                vm.setDevice(RemoteViewModel.Device.RX)
            } else {
                vm.selectRx(rxs[i].id)
            }
        },
        modifier,
    )
}


/** «Дослушать»: список, из которого ресивер играет трек, → «Недослушанное». Подпись — бегущей строкой. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun SaveToContinueBtn(vm: RemoteViewModel, modifier: Modifier = Modifier) {
    val sshape = skinShape(14)
    Column(
        modifier.height(64.dp).clip(sshape).background(Pal.card).skinBorder(1.dp, Pal.stroke, sshape)
            .clickable { vm.saveToContinue() }
            .padding(horizontal = 12.dp, vertical = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.BookmarkAdd, null, tint = Pal.text, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(8.dp))
            Text(stringResource(R.string.save_continue), color = Pal.text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
        }
        Text(
            stringResource(R.string.save_continue_sub), color = Pal.dim, fontSize = 11.sp, maxLines = 1,
            modifier = Modifier.basicMarquee(iterations = Int.MAX_VALUE, initialDelayMillis = 1500),
        )
    }
}

/** 🌙 Таймер сна ресивера: нажатие — меню «Выкл / 15 / 30 / 60 / 90 мин»; пока таймер идёт — луна цвета акцента и минуты. */
@Composable
private fun SleepMoon(vm: RemoteViewModel, modifier: Modifier = Modifier) {
    var open by remember { mutableStateOf(false) }
    val until by vm.sleepUntil.collectAsStateWithLifecycle()
    val nowMs by rememberNowMs(until > 0L)
    // nowMs тикает раз в секунду, пока таймер идёт, — минуты обновляются сами
    val left = if (until > 0L && nowMs > 0L) ((until - System.currentTimeMillis() + 59_999L) / 60_000L).coerceAtLeast(0L) else 0L
    val on = left > 0L
    val shape = skinShape(14)
    Box(modifier) {
        // компактная кнопка в ряду «Без звука · 🌙 · ⚙»: пока таймер идёт — луна цвета акцента и минуты рядом
        Row(
            Modifier.height(46.dp).widthIn(min = 46.dp).clip(shape).background(if (on) Pal.greenDark else Pal.card2)
                .skinBorder(1.dp, if (on) Pal.green else Color.Transparent, shape)
                .clickable { open = true }
                .padding(horizontal = if (on) 10.dp else 0.dp),
            horizontalArrangement = Arrangement.Center,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Rounded.Bedtime, stringResource(R.string.sleep_timer), tint = if (on) Pal.green else Pal.text, modifier = Modifier.size(22.dp))
            if (on) {
                Spacer(Modifier.width(6.dp))
                Text(stringResource(R.string.sleep_left, left.toInt()), color = Pal.green, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
            }
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }, containerColor = Pal.card2) {
            listOf(0, 15, 30, 60, 90).forEach { m ->
                DropdownMenuItem(
                    text = {
                        Text(
                            if (m == 0) stringResource(R.string.sleep_off_item) else stringResource(R.string.sleep_min_item, m),
                            color = Pal.text,
                        )
                    },
                    onClick = {
                        open = false
                        vm.sleepTimer(m)
                    },
                )
            }
        }
    }
}
