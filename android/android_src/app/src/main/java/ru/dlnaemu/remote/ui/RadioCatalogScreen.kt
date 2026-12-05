package ru.dlnaemu.remote.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.Place
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import ru.dlnaemu.remote.R
import ru.dlnaemu.remote.RemoteViewModel
import ru.dlnaemu.remote.data.VtNode
import ru.dlnaemu.remote.data.VtStation

/** Каталог радио vTuner: Жанры / Страны / Языки → папки → станции (▶ играть, ⭐ в избранное). */
@Composable
fun RadioCatalogScreen(vm: RemoteViewModel) {
    val stack by vm.vtStack.collectAsStateWithLifecycle()
    val level by vm.vtLevel.collectAsStateWithLifecycle()
    val loading by vm.vtLoading.collectAsStateWithLifecycle()
    val error by vm.vtError.collectAsStateWithLifecycle()
    val launching by vm.launching.collectAsStateWithLifecycle()
    var favFor by remember { mutableStateOf<VtStation?>(null) }

    val genre = stringResource(R.string.by_genre)
    val country = stringResource(R.string.by_country)
    val language = stringResource(R.string.by_language)
    val title = stack.lastOrNull()?.title ?: stringResource(R.string.radio_catalog)

    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 24.dp)) {
        item {
            Row(
                Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 20.dp, bottom = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                BackBtn(stringResource(R.string.back)) { vm.vtBack() }
                Text(
                    title, color = Pal.text, fontSize = 22.sp, fontWeight = FontWeight.Bold,
                    maxLines = 2, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f).padding(start = 14.dp),
                )
            }
        }

        if (stack.isEmpty()) {
            item {
                FolderRow(genre, icon = Icons.Rounded.MusicNote, onClick = { vm.vtGo(VtNode("Format", "", genre)) })
            }
            item {
                FolderRow(country, icon = Icons.Rounded.Place, onClick = { vm.vtGo(VtNode("Location", "", country)) })
            }
            item {
                FolderRow(language, icon = Icons.Rounded.Language, onClick = { vm.vtGo(VtNode("Language", "", language)) })
            }
            return@LazyColumn
        }

        val by = stack.first().by
        val lv = level
        when {
            loading -> item { CenterLoading() }
            error.isNotBlank() -> item { MessageBlock(error, stringResource(R.string.refresh)) { vm.vtReload() } }
            lv != null -> {
                if (lv.folders.isEmpty() && lv.stations.isEmpty()) item { MessageBlock(stringResource(R.string.empty)) }
                items(lv.folders, key = { "vf-" + it.path }) { f ->
                    FolderRow(title = f.title, onClick = { vm.vtGo(VtNode(by, f.path, f.title)) })
                }
                items(lv.stations, key = { "vs-" + it.id + "-" + it.k }) { s ->
                    TrackRow(
                        title = s.name,
                        subtitle = if (s.bitrate > 0) "${s.bitrate} kbps" else "",
                        cover = "", seed = s.name, current = false, radio = true,
                        onClick = { vm.playVt(s) },
                    ) {
                        if (launching == "v:${s.id}") {
                            CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                        }
                        Icon(
                            Icons.Rounded.StarBorder, stringResource(R.string.add_to_fav), tint = Pal.dim,
                            modifier = Modifier.padding(start = 8.dp).size(26.dp).clickable { favFor = s },
                        )
                    }
                }
            }
            else -> item { CenterLoading() }
        }
    }

    val st = favFor
    if (st != null) FavDialog(vm, st) { favFor = null }
}

@Composable
private fun FavDialog(vm: RemoteViewModel, st: VtStation, onDismiss: () -> Unit) {
    val lists by vm.favLists.collectAsStateWithLifecycle()
    var creating by remember { mutableStateOf(false) }
    var name by remember { mutableStateOf("") }
    LaunchedEffect(Unit) { vm.loadFavLists() }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = Pal.card,
        title = { Text(stringResource(R.string.add_to_fav), color = Pal.text) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text(st.name, color = Pal.dim, fontSize = 14.sp, modifier = Modifier.padding(bottom = 10.dp))
                lists.forEach { pl ->
                    Row(
                        Modifier.fillMaxWidth().clickable { vm.vtFav(st, pl.id, ""); onDismiss() }.padding(vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Icon(Icons.Rounded.Star, null, tint = Pal.green, modifier = Modifier.size(20.dp))
                        Text(
                            pl.title, color = Pal.text, fontSize = 15.sp, maxLines = 1, overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f).padding(start = 12.dp),
                        )
                        Text(pl.count.toString(), color = Pal.dim, fontSize = 12.sp)
                    }
                }
                if (creating) {
                    OutlinedTextField(
                        value = name,
                        onValueChange = { name = it },
                        singleLine = true,
                        placeholder = { Text(stringResource(R.string.playlist_name), color = Pal.dim) },
                        colors = OutlinedTextFieldDefaults.colors(
                            focusedBorderColor = Pal.green, unfocusedBorderColor = Pal.stroke,
                            cursorColor = Pal.green, focusedTextColor = Pal.text, unfocusedTextColor = Pal.text,
                        ),
                        modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
                    )
                } else {
                    Text(
                        stringResource(R.string.new_playlist), color = Pal.green, fontSize = 15.sp, fontWeight = FontWeight.Medium,
                        modifier = Modifier.fillMaxWidth().clickable { creating = true }.padding(vertical = 12.dp),
                    )
                }
            }
        },
        confirmButton = {
            if (creating) {
                TextButton(onClick = {
                    if (name.isNotBlank()) {
                        vm.vtFav(st, "", name.trim())
                        onDismiss()
                    }
                }) { Text(stringResource(R.string.add), color = Pal.green) }
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel), color = Pal.dim) } },
    )
}
