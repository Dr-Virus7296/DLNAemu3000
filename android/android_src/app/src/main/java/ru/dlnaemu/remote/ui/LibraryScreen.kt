package ru.dlnaemu.remote.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.QueueMusic
import androidx.compose.material.icons.automirrored.rounded.ViewList
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.GridView
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.PushPin
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Sensors
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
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
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import ru.dlnaemu.remote.R
import ru.dlnaemu.remote.RemoteViewModel
import ru.dlnaemu.remote.RemoteViewModel.Conn
import ru.dlnaemu.remote.data.Playlist

@Composable
fun LibraryScreen(vm: RemoteViewModel, onOpenQueue: () -> Unit, onOpenSearch: (String) -> Unit, onOpenSettings: () -> Unit) {
    val lib by vm.library.collectAsStateWithLifecycle()
    val conn by vm.conn.collectAsStateWithLifecycle()
    val launching by vm.launching.collectAsStateWithLifecycle()
    var listMode by rememberSaveable { mutableStateOf(false) }

    LaunchedEffect(conn) { if (conn == Conn.ONLINE) vm.loadLibrary() }

    val all = lib?.radio.orEmpty()

    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 24.dp)) {
        item {
            ScreenHeader(stringResource(R.string.library_title)) {
                SquareBtn(
                    if (listMode) Icons.Rounded.GridView else Icons.AutoMirrored.Rounded.ViewList,
                    null, { listMode = !listMode }, size = 52.dp,
                )
            }
        }

        if (conn != Conn.ONLINE && lib == null) {
            item {
                EmptyCard(
                    if (conn == Conn.NONE) stringResource(R.string.not_configured) else stringResource(R.string.connecting),
                    if (conn == Conn.NONE || conn == Conn.OFFLINE) stringResource(R.string.open_settings) else null,
                    onOpenSettings,
                )
            }
            return@LazyColumn
        }

        item { SectionLabel(stringResource(R.string.quick_access)) }
        item {
            QuickRow(Icons.Rounded.Folder, stringResource(R.string.catalogs), stringResource(R.string.catalogs_sub)) { vm.openCatalog("0") }
        }
        item {
            QuickRow(Icons.Rounded.Sensors, stringResource(R.string.radio_catalog), stringResource(R.string.radio_catalog_sub)) { vm.openVt() }
        }
        item {
            QuickRow(Icons.AutoMirrored.Rounded.QueueMusic, stringResource(R.string.up_next), stringResource(R.string.up_next_sub), onOpenQueue)
        }

        if (all.isNotEmpty()) {
            item { SectionLabel(stringResource(R.string.radio)) }
            if (listMode) {
                items(all, key = { "pl-" + it.id }) { p ->
                    PlaylistRow(vm, p, launching == "st:${p.id}:0")
                }
            } else {
                items(all.chunked(2), key = { "pg-" + it.first().id }) { pair ->
                    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                        pair.forEach { p -> Tile(vm, p, launching == "st:${p.id}:0", Modifier.weight(1f)) }
                        if (pair.size == 1) Spacer(Modifier.weight(1f))
                    }
                }
            }
        }
    }
}

@Composable
private fun EmptyCard(text: String, action: String?, onAction: () -> Unit) {
    Column(
        Modifier.fillMaxWidth().padding(20.dp).clip(skinShape(20)).background(Pal.card).padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(text, color = Pal.dim, fontSize = 15.sp)
        if (action != null) {
            Spacer(Modifier.size(14.dp))
            Button(
                onClick = onAction,
                colors = ButtonDefaults.buttonColors(containerColor = Pal.button, contentColor = Pal.onGreen),
                shape = skinShape(14),
            ) { Text(action) }
        }
    }
}

@Composable
private fun QuickRow(icon: androidx.compose.ui.graphics.vector.ImageVector, title: String, sub: String, onClick: () -> Unit) {
    Row(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 4.dp)
            .clip(skinShape(16))
            .background(Pal.card)
            .clickable(onClick = onClick)
            .padding(14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(40.dp).clip(skinShape(12)).background(Pal.card2), contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = Pal.green, modifier = Modifier.size(22.dp))
        }
        Column(Modifier.weight(1f).padding(start = 14.dp)) {
            Text(title, color = Pal.text, fontSize = 15.sp, fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(sub, color = Pal.dim, fontSize = 12.sp, maxLines = 1)
        }
    }
}

@Composable
private fun Tile(vm: RemoteViewModel, p: Playlist, busy: Boolean, modifier: Modifier) {
    Column(modifier) {
        Box(
            Modifier
                .fillMaxWidth()
                .aspectRatio(1f)
                .clip(skinShape(20))
                .clickable { vm.open(p) },
        ) {
            GenArt(p.title, Modifier.fillMaxSize(), radio = p.recent)
            Box(
                Modifier
                    .align(Alignment.BottomEnd)
                    .padding(10.dp)
                    .size(40.dp)
                    .clip(skinCircle)
                    .background(Pal.bg.copy(alpha = 0.75f))
                    .skinBorder(1.dp, Pal.stroke, skinCircle)
                    .clickable { vm.playStation(p.id, 0) },
                contentAlignment = Alignment.Center,
            ) {
                if (busy) CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(18.dp))
                else Icon(Icons.Rounded.PlayArrow, null, tint = Pal.text, modifier = Modifier.size(22.dp))
            }
        }
        // название целиком, до трёх строк
        Text(
            p.title, Modifier.padding(top = 8.dp), color = Pal.text, fontSize = 15.sp, fontWeight = FontWeight.Medium,
            maxLines = 3, overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun PlaylistRow(vm: RemoteViewModel, p: Playlist, busy: Boolean) {
    TrackRow(
        title = p.title,
        subtitle = stringResource(R.string.stations_count, p.count),
        cover = "",
        seed = p.title,
        current = false,
        radio = p.recent,
        onClick = { vm.open(p) },
    ) {
        if (busy) CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
        else Icon(Icons.Rounded.PlayArrow, null, tint = Pal.text, modifier = Modifier.size(28.dp).clickable { vm.playStation(p.id, 0) })
    }
}
