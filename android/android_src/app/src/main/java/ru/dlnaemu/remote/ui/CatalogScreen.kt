package ru.dlnaemu.remote.ui

import androidx.compose.foundation.layout.Box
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
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Waves
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Shuffle
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.material3.Text
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import ru.dlnaemu.remote.R
import ru.dlnaemu.remote.RemoteViewModel
import ru.dlnaemu.remote.data.CatTrack

/** «Каталоги»: те же папки и треки, что во вкладке «Каталоги» веб-панели. Оформлено как экран альбома. */
@Composable
fun CatalogScreen(vm: RemoteViewModel) {
    val page by vm.catPage.collectAsStateWithLifecycle()
    val loading by vm.catLoading.collectAsStateWithLifecycle()
    val error by vm.catError.collectAsStateWithLifecycle()
    val now by vm.now.collectAsStateWithLifecycle()
    val launching by vm.launching.collectAsStateWithLifecycle()
    val tagEdit by vm.tagEdit.collectAsStateWithLifecycle()
    var menuTrack by remember { mutableStateOf<CatTrack?>(null) }
    var deleteTrack by remember { mutableStateOf<CatTrack?>(null) }

    val p = page
    var editing by rememberSaveable { mutableStateOf(false) }
    var playlisting by rememberSaveable { mutableStateOf(false) }
    if (playlisting && p != null) {
        // создание/правка локального плейлиста — режим «Плейлист» веб-каталога (галочки по папкам, порядок, ✓ сохранить)
        val enc = java.net.URLEncoder.encode(p.id, "UTF-8")
        WebScreen(vm.webBase(), "/browse?embed=1&id=$enc", stringResource(R.string.playlist), playlistMode = true) {
            playlisting = false
            vm.catGo(p.id)
        }
        return
    }
    if (editing && p != null) {
        // правка тегов — та же страница, что в веб-панели (режим редактирования включается сам)
        val enc = java.net.URLEncoder.encode(p.id, "UTF-8")
        WebScreen(vm.webBase(), "/browse?embed=1&id=$enc", p.title, editMode = true) {
            editing = false
            vm.catGo(p.id)
        }
        return
    }
    menuTrack?.let { t ->
        TrackActionsDialog(
            track = t,
            onTags = { menuTrack = null; vm.openTagEditor(t) },
            onDelete = { menuTrack = null; deleteTrack = t },
            onDismiss = { menuTrack = null },
        )
    }
    deleteTrack?.let { t ->
        ConfirmDeleteDialog(t, onConfirm = { deleteTrack = null; vm.deleteTrack(t) }, onDismiss = { deleteTrack = null })
    }
    tagEdit?.let { te -> TagEditDialog(te, onSave = { vm.saveTags(te.track, it) }, onDismiss = { vm.closeTagEditor() }) }
    // у каждой папки свой список: при переходе всегда начинаем сверху, а не с места, где остановились в прошлой
    val listState = remember(p?.id) { LazyListState() }
    val rootTitle = stringResource(R.string.catalogs)
    val title = if (p == null || p.root) rootTitle else p.title
    val crumbs = p?.chain?.joinToString(" › ") { it.title }.orEmpty()
    val tracks = p?.tracks.orEmpty()
    val current = if (now.hasTrack) tracks.firstOrNull { it.title == now.title || it.full == now.title } else null
    val playingHere = current != null && now.isPlaying

    LazyColumn(Modifier.fillMaxSize(), state = listState, contentPadding = PaddingValues(bottom = 24.dp)) {
        item {
            Row(
                Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 20.dp, bottom = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                BackBtn(stringResource(R.string.back)) { vm.catBack() }
                Column(Modifier.weight(1f).padding(start = 14.dp)) {
                    Text(title, color = Pal.text, fontSize = 22.sp, fontWeight = FontWeight.Bold, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    if (p != null && !p.root && p.parentTitle.isNotBlank()) {
                        Text(
                            stringResource(R.string.back_to, p.parentTitle), color = Pal.dim, fontSize = 13.sp,
                            maxLines = 1, overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
                if (p != null && p.localDir) {
                    Spacer(Modifier.width(8.dp))
                    PlaylistBtn(stringResource(R.string.playlist)) { playlisting = true }
                }
                if (p != null && p.editable) {
                    Spacer(Modifier.width(8.dp))
                    SquareBtn(Icons.Rounded.Edit, stringResource(R.string.edit_tags), { editing = true }, size = 52.dp)
                }
            }
        }
        if (crumbs.isNotBlank()) {
            item {
                Text(
                    crumbs, color = Pal.dim, fontSize = 12.sp, maxLines = 2, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.padding(horizontal = 20.dp).padding(bottom = 8.dp),
                )
            }
        }

        if (p == null) {
            item {
                when {
                    loading -> CenterLoading()
                    error.isNotBlank() -> MessageBlock(error, stringResource(R.string.refresh)) { vm.openCatalog("0") }
                    else -> Box(Modifier.height(1.dp))
                }
            }
            return@LazyColumn
        }

        if (p.folders.isNotEmpty()) {
            item { SectionLabel(stringResource(R.string.folders), Modifier.padding(top = 8.dp)) }
            items(p.folders, key = { "f-" + it.id }) { f ->
                if (f.isWave) {
                    // волна Deezer Flow: включается сразу, список слотов не открываем (он подгружается динамически)
                    FolderRow(
                        title = f.title, icon = Icons.Rounded.Waves, onClick = { vm.playWave(f) },
                        trailing = {
                            if (launching == "c:${f.id}") {
                                CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                            } else {
                                Icon(Icons.Rounded.PlayArrow, stringResource(R.string.wave_play), tint = Pal.text, modifier = Modifier.size(26.dp))
                            }
                        },
                    )
                } else {
                    FolderRow(title = f.title, onClick = { vm.catGo(f.id) })
                }
            }
        }

        if (tracks.isNotEmpty()) {
            item {
                ActionRow(
                    playing = playingHere,
                    label = stringResource(if (playingHere) R.string.pause else R.string.play),
                    onMain = { if (current != null) vm.togglePlay() else vm.playCatTrack(tracks.first()) },
                    modifier = Modifier.padding(top = 14.dp),
                ) {
                    Spacer(Modifier.size(10.dp))
                    SquareBtn(Icons.Rounded.Shuffle, stringResource(R.string.shuffle_play), {
                        vm.playCatTrack(tracks.random())
                    }, size = 52.dp)
                }
            }
        }

        if (tracks.isNotEmpty()) {
            item {
                SectionLabel(
                    stringResource(R.string.songs) + if (p.total > tracks.size + p.folders.size) "  ·  " + stringResource(R.string.items_total, p.next, p.total) else "",
                    Modifier.padding(top = 8.dp),
                )
            }
            items(tracks, key = { "t-" + it.idx + "-" + it.id }) { t ->
                val cur = current != null && t.id == current.id
                TrackRow(
                    title = t.title,
                    subtitle = t.artist,
                    cover = t.cover,
                    seed = t.full,
                    current = cur,
                    onClick = { if (cur) vm.togglePlay() else vm.playCatTrack(t) },
                    onLongClick = if (p.editable && vm.isLocal(t)) ({ menuTrack = t }) else null,
                ) {
                    if (launching == "c:${t.id}") {
                        CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                    } else if (p.editable && vm.isLocal(t)) {
                        IconButton(onClick = { menuTrack = t }) {
                            Icon(Icons.Rounded.MoreVert, stringResource(R.string.track_actions), tint = Pal.dim)
                        }
                    }
                }
            }
        }

        if (p.folders.isEmpty() && tracks.isEmpty() && !loading) {
            item { MessageBlock(stringResource(R.string.empty)) }
        }

        if (p.hasMore) {
            item(key = "more-" + p.next) {
                LaunchedEffect(p.next) { vm.catMore() }
                CenterLoading()
            }
        } else if (loading) {
            item { CenterLoading() }
        }
        if (error.isNotBlank()) {
            item { MessageBlock(error) }
        }
    }
}
