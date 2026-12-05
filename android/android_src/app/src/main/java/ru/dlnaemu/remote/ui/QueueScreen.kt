package ru.dlnaemu.remote.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import ru.dlnaemu.remote.R
import ru.dlnaemu.remote.RemoteViewModel
import ru.dlnaemu.remote.RemoteViewModel.Conn

@Composable
fun QueueScreen(vm: RemoteViewModel, onOpenCatalog: (String) -> Unit) {
    val q by vm.queue.collectAsStateWithLifecycle()
    val loading by vm.queueLoading.collectAsStateWithLifecycle()
    val err by vm.queueError.collectAsStateWithLifecycle()
    val conn by vm.conn.collectAsStateWithLifecycle()
    val now by vm.now.collectAsStateWithLifecycle()
    val launching by vm.launching.collectAsStateWithLifecycle()

    // очередь обновляется при открытии и когда сменился трек
    LaunchedEffect(conn, now.title) { if (conn == Conn.ONLINE) vm.loadQueue() }

    val listState = rememberLazyListState()
    val curIdx = q?.items?.indexOfFirst { it.current } ?: -1
    // список открывается на играющем треке (а не с начала); дальше следует за ним при смене трека.
    // Перед треком — шапка списка (ссылка на папку и подпись), поэтому смещаем индекс на её длину.
    val headItems = (if (q?.folder.orEmpty().isNotBlank()) 1 else 0) + (if (!q?.title.isNullOrBlank()) 1 else 0)
    LaunchedEffect(curIdx, q?.title, q?.items?.size) {
        if (curIdx >= 0) listState.scrollToItem((headItems + curIdx - 1).coerceAtLeast(0))
    }

    Column(Modifier.fillMaxSize()) {
        ScreenHeader(stringResource(R.string.up_next)) {
            SquareBtn(Icons.Rounded.Refresh, stringResource(R.string.refresh), { vm.loadQueue() }, size = 52.dp)
        }
        val items = q?.items.orEmpty()
        when {
            loading && q == null -> Box(Modifier.fillMaxWidth().padding(32.dp), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(28.dp))
            }
            q == null -> Text(
                err.ifBlank { stringResource(R.string.queue_empty) }, color = Pal.dim, fontSize = 15.sp,
                modifier = Modifier.padding(20.dp),
            )
            else -> LazyColumn(Modifier.fillMaxSize(), state = listState, contentPadding = PaddingValues(bottom = 24.dp)) {
                val folder = q?.folder.orEmpty()
                if (folder.isNotBlank()) {
                    item(key = "open-folder") {
                        FolderRow(
                            title = stringResource(R.string.open_folder),
                            subtitle = q?.chain?.joinToString(" › ") { it.title }.orEmpty(),
                            onClick = { onOpenCatalog(folder) },
                        )
                    }
                }
                if (!q?.title.isNullOrBlank()) item { SectionLabel(q?.title.orEmpty()) }
                itemsIndexed(items, key = { i, it -> "$i-${it.key}-${it.title}" }) { i, t ->
                    TrackRow(
                        title = t.title,
                        subtitle = listOf(t.artist, t.album).filter { it.isNotBlank() }.joinToString(" · "),
                        cover = t.cover, seed = t.artist + t.album + t.title, current = t.current,
                        index = i + 1,
                        onClick = { if (t.playable && !t.current) vm.playQueue(t.key) },
                    ) {
                        if (launching == "q:${t.key}") CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                        else if (t.duration > 0) Text("%d:%02d".format(t.duration / 60, t.duration % 60), color = Pal.dim, fontSize = 12.sp)
                    }
                }
            }
        }
    }
}
