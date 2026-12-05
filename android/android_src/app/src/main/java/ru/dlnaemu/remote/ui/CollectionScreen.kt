package ru.dlnaemu.remote.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.PushPin
import androidx.compose.material.icons.rounded.Shuffle
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import ru.dlnaemu.remote.R
import ru.dlnaemu.remote.RemoteViewModel
import ru.dlnaemu.remote.data.Playlist

/** Подборка (плейлист радио): шапка, кнопки, список станций — как экран альбома. */
@Composable
fun CollectionScreen(vm: RemoteViewModel, p: Playlist) {
    val list by vm.stations.collectAsStateWithLifecycle()
    val now by vm.now.collectAsStateWithLifecycle()
    val launching by vm.launching.collectAsStateWithLifecycle()

    val items = list?.items.orEmpty()
    val curIdx = items.indexOfFirst { it.current }
    val hasCurrent = curIdx >= 0 && now.online && !now.standby
    val playingHere = hasCurrent && now.isPlaying

    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 24.dp)) {
        item {
            Box(Modifier.padding(start = 16.dp, top = 20.dp)) {
                SquareBtn(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(R.string.back), { vm.close() }, size = 52.dp)
            }
        }
        item {
            Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                Cover("", p.title, Modifier.size(112.dp), radio = p.recent, corner = 18.dp)
                Column(Modifier.weight(1f).padding(start = 16.dp)) {
                    Text(p.title, color = Pal.text, fontSize = 22.sp, fontWeight = FontWeight.Bold, maxLines = 4, overflow = TextOverflow.Ellipsis)
                    Spacer(Modifier.height(4.dp))
                    Text(stringResource(R.string.radio), color = Pal.dim, fontSize = 15.sp)
                    Spacer(Modifier.height(10.dp))
                    Text(stringResource(R.string.stations_count, p.count), color = Pal.dim, fontSize = 12.sp)
                }
            }
        }
        item {
            Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                Row(
                    Modifier
                        .weight(1f)
                        .height(52.dp)
                        .clip(skinShape(14))
                        .skinPrimary()
                        .clickable {
                            if (hasCurrent) vm.togglePlay() else if (items.isNotEmpty()) vm.playStation(p.id, 0)
                        },
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = androidx.compose.foundation.layout.Arrangement.Center,
                ) {
                    Icon(if (playingHere) Icons.Rounded.Pause else Icons.Rounded.PlayArrow, null, tint = Pal.onGreen)
                    Spacer(Modifier.size(8.dp))
                    Text(
                        stringResource(if (playingHere) R.string.pause else R.string.play),
                        color = Pal.onGreen, fontWeight = FontWeight.SemiBold, fontSize = 16.sp,
                    )
                }
                Spacer(Modifier.size(10.dp))
                SquareBtn(Icons.Rounded.Shuffle, stringResource(R.string.shuffle), {
                    if (items.isNotEmpty()) vm.playStation(p.id, items.indices.random())
                }, size = 52.dp)
            }
        }
        item { SectionLabel(stringResource(R.string.stations), Modifier.padding(top = 12.dp)) }
        if (list == null) {
            item {
                Box(Modifier.fillMaxWidth().padding(32.dp), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(28.dp))
                }
            }
        }
        itemsIndexed(items, key = { _, s -> "${s.pid}:${s.idx}" }) { i, s ->
            TrackRow(
                title = s.title, subtitle = "", cover = "", seed = p.title + s.title,
                current = s.current, index = i + 1,
                onClick = { vm.playStation(s.pid, s.idx) },
            ) {
                if (launching == "st:${s.pid}:${s.idx}") {
                    CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                }
            }
        }
    }
}
