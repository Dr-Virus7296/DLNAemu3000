package ru.dlnaemu.remote.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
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
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.IconButton
import androidx.compose.runtime.derivedStateOf
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import ru.dlnaemu.remote.data.DlTarget
import ru.dlnaemu.remote.data.OpenAlbum
import ru.dlnaemu.remote.data.SearchCard
import ru.dlnaemu.remote.data.TrackHit
import kotlinx.coroutines.delay
import ru.dlnaemu.remote.R
import ru.dlnaemu.remote.RemoteViewModel
import ru.dlnaemu.remote.RemoteViewModel.Conn

@Composable
fun SearchScreen(vm: RemoteViewModel, presetSite: String, onOpenSettings: () -> Unit) {
    val lib by vm.library.collectAsStateWithLifecycle()
    val conn by vm.conn.collectAsStateWithLifecycle()
    val results by vm.results.collectAsStateWithLifecycle()
    val searching by vm.searching.collectAsStateWithLifecycle()
    val moreLoading by vm.searchMoreLoading.collectAsStateWithLifecycle()
    val error by vm.searchError.collectAsStateWithLifecycle()
    val launching by vm.launching.collectAsStateWithLifecycle()
    val stack by vm.openStack.collectAsStateWithLifecycle()
    val sites = lib?.sites.orEmpty()

    var query by rememberSaveable { mutableStateOf("") }
    var site by rememberSaveable { mutableStateOf("") }
    val focus = LocalFocusManager.current
    val listState = rememberLazyListState()
    // дошли почти до конца списка — подгружаем следующую страницу (пагинация поиска)
    val nearEnd by remember {
        derivedStateOf {
            val li = listState.layoutInfo
            val last = li.visibleItemsInfo.lastOrNull()?.index ?: 0
            li.totalItemsCount > 0 && last >= li.totalItemsCount - 3
        }
    }

    LaunchedEffect(conn) { if (conn == Conn.ONLINE && lib == null) vm.loadLibrary() }
    LaunchedEffect(presetSite) { if (presetSite.isNotBlank()) site = presetSite }
    LaunchedEffect(sites) { if (site.isBlank() || sites.none { it.id == site }) site = sites.firstOrNull()?.id.orEmpty() }
    LaunchedEffect(query, site) {
        delay(450)                       // не искать на каждую букву
        vm.search(site, query)
    }
    LaunchedEffect(nearEnd, results.tracks.size, results.hasMore) {
        if (nearEnd && results.hasMore) vm.searchMore()
    }

    if (stack.isNotEmpty()) {            // «провалились» в карточку исполнителя / альбома
        OpenScreen(vm)
        return
    }

    Column(Modifier.fillMaxSize()) {
        ScreenHeader(stringResource(R.string.search_title))

        if (conn != Conn.ONLINE) {
            Box(Modifier.fillMaxWidth().padding(20.dp)) {
                Text(stringResource(R.string.not_connected_hint), color = Pal.dim, fontSize = 15.sp, modifier = Modifier.clickable(onClick = onOpenSettings))
            }
            return@Column
        }
        if (sites.isEmpty()) {
            Box(Modifier.fillMaxWidth().padding(20.dp)) { Text(stringResource(R.string.no_sources), color = Pal.dim, fontSize = 15.sp) }
            return@Column
        }

        LazyRow(contentPadding = PaddingValues(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            items(sites, key = { it.id }) { s ->
                val sel = s.id == site
                Box(
                    Modifier
                        .clip(skinShape(12))
                        .background(if (sel) Pal.greenDark else Pal.card)
                        .skinBorder(1.dp, if (sel) Pal.green else Pal.stroke, skinShape(12))
                        .clickable { site = s.id }
                        .padding(horizontal = 14.dp, vertical = 9.dp),
                ) { Text(s.title, color = if (sel) Pal.green else Pal.text, fontSize = 14.sp, fontWeight = FontWeight.Medium) }
            }
        }

        OutlinedTextField(
            value = query,
            onValueChange = { query = it },
            singleLine = true,
            placeholder = { Text(stringResource(R.string.search_hint), color = Pal.dim) },
            leadingIcon = { Icon(Icons.Rounded.Search, null, tint = Pal.dim) },
            shape = skinShape(16),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { focus.clearFocus(); vm.search(site, query) }),
            colors = OutlinedTextFieldDefaults.colors(
                focusedContainerColor = Pal.card, unfocusedContainerColor = Pal.card,
                focusedBorderColor = Pal.green, unfocusedBorderColor = Pal.stroke,
                cursorColor = Pal.green, focusedTextColor = Pal.text, unfocusedTextColor = Pal.text,
            ),
            modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp),
        )

        val nothing = results.tracks.isEmpty() && results.artists.isEmpty() && results.albums.isEmpty()
        when {
            searching -> Box(Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(28.dp))
            }
            error.isNotBlank() -> Text(error, color = Pal.dim, fontSize = 14.sp, modifier = Modifier.padding(20.dp))
            query.trim().length >= 2 && nothing -> Text(stringResource(R.string.nothing_found), color = Pal.dim, fontSize = 14.sp, modifier = Modifier.padding(20.dp))
            else -> LazyColumn(Modifier.fillMaxSize(), state = listState, contentPadding = PaddingValues(bottom = 24.dp)) {
                if (results.artists.isNotEmpty()) {
                    item(key = "h-artists") { SectionTitle(stringResource(R.string.search_artists)) }
                    item(key = "artists") {
                        CardRow(results.artists, round = true, onClick = { vm.openCard(site, "artist", it) })
                    }
                }
                if (results.albums.isNotEmpty()) {
                    item(key = "h-albums") { SectionTitle(stringResource(R.string.search_albums)) }
                    item(key = "albums") {
                        CardRow(results.albums, round = false, onClick = { vm.openCard(site, "album", it) })
                    }
                }
                if (results.tracks.isNotEmpty() && (results.artists.isNotEmpty() || results.albums.isNotEmpty())) {
                    item(key = "h-tracks") { SectionTitle(stringResource(R.string.search_tracks)) }
                }
                items(results.tracks, key = { "t" + it.id }) { t ->
                    HitRow(
                        site = site, t = t, launching = launching == "s:${t.id}",
                        onPlay = { vm.playHit(site, t, query) },
                        onDownload = { vm.askDownload(hitTarget(site, t)) },
                    )
                }
                if (results.hasMore) {
                    item(key = "more") { MoreButton(moreLoading) { vm.searchMore() } }
                }
            }
        }
    }
}

private fun hitTarget(site: String, t: TrackHit) =
    DlTarget(site = site, id = t.id, artist = t.artist, title = t.title, album = t.album, pageUrl = t.pageUrl)

@Composable
private fun SectionTitle(text: String) {
    Text(text, color = Pal.text, fontSize = 18.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(start = 20.dp, end = 20.dp, top = 12.dp, bottom = 8.dp))
}

@Composable
private fun CardRow(cards: List<SearchCard>, round: Boolean, onClick: (SearchCard) -> Unit) {
    LazyRow(contentPadding = PaddingValues(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        items(cards, key = { it.id }) { c ->
            Column(
                Modifier.width(112.dp).clip(skinShape(14)).clickable { onClick(c) },
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Cover(c.cover, c.title + c.subtitle, Modifier.size(112.dp), corner = if (round) 56.dp else 14.dp)
                Text(
                    c.title, color = Pal.text, fontSize = 13.sp, fontWeight = FontWeight.Medium, maxLines = 2,
                    overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center, modifier = Modifier.padding(top = 6.dp),
                )
                if (c.subtitle.isNotBlank()) {
                    Text(c.subtitle, color = Pal.dim, fontSize = 11.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center)
                }
            }
        }
    }
}

@Composable
private fun HitRow(site: String, t: TrackHit, launching: Boolean, onPlay: () -> Unit, onDownload: () -> Unit) {
    TrackRow(
        title = t.title,
        subtitle = listOf(t.artist, t.album.ifBlank { t.folder }).filter { it.isNotBlank() }.joinToString(" · "),
        cover = t.cover, seed = t.artist + t.album + t.title, current = false,
        onClick = onPlay,
    ) {
        DownloadIcon(onDownload)
        if (launching) CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
        else Icon(Icons.Rounded.PlayArrow, null, tint = Pal.text, modifier = Modifier.size(26.dp))
    }
}

@Composable
private fun MoreButton(loading: Boolean, onClick: () -> Unit) {
    Box(Modifier.fillMaxWidth().padding(16.dp), contentAlignment = Alignment.Center) {
        if (loading) {
            CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(26.dp))
        } else {
            Box(
                Modifier
                    .clip(skinShape(12))
                    .background(Pal.card)
                    .skinBorder(1.dp, Pal.stroke, skinShape(12))
                    .clickable(onClick = onClick)
                    .padding(horizontal = 20.dp, vertical = 10.dp),
            ) { Text(stringResource(R.string.show_more), color = Pal.text, fontSize = 14.sp) }
        }
    }
}

/** Карточка исполнителя / альбома: вкладки Альбомы · Синглы · Треки, пагинация, воспроизведение с продолжением списка. */
@Composable
fun OpenScreen(vm: RemoteViewModel) {
    val stack by vm.openStack.collectAsStateWithLifecycle()
    val page by vm.openPage.collectAsStateWithLifecycle()
    val loading by vm.openLoading.collectAsStateWithLifecycle()
    val error by vm.openError.collectAsStateWithLifecycle()
    val launching by vm.launching.collectAsStateWithLifecycle()
    val listState = rememberLazyListState()
    val nearEnd by remember {
        derivedStateOf {
            val li = listState.layoutInfo
            val last = li.visibleItemsInfo.lastOrNull()?.index ?: 0
            li.totalItemsCount > 0 && last >= li.totalItemsCount - 3
        }
    }
    val more = page?.let { it.page < it.pages } ?: false
    LaunchedEffect(nearEnd, page?.page, more) { if (nearEnd && more) vm.openMore() }
    val frame = stack.lastOrNull()
    if (frame == null) return

    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(start = 8.dp, end = 12.dp, top = 12.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { vm.openBack() }) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(R.string.back), tint = Pal.text)
            }
            Cover(frame.cover, frame.title, Modifier.size(44.dp), corner = if (frame.kind == "artist") 22.dp else 10.dp)
            Text(
                frame.title, color = Pal.text, fontSize = 20.sp, fontWeight = FontWeight.SemiBold, maxLines = 2,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f).padding(horizontal = 12.dp),
            )
            if (frame.alb.isBlank() && frame.id.isNotBlank()) {
                IconButton(onClick = { vm.playCard(frame.site, frame.kind, frame.id, frame.title) }) {
                    if (launching == "c:${frame.id}") CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(22.dp))
                    else Icon(Icons.Rounded.PlayArrow, stringResource(R.string.play_all), tint = Pal.text, modifier = Modifier.size(30.dp))
                }
            }
        }

        val p = page
        if (p != null && p.hasTabs) {
            val tabs = buildList {
                if (p.albumsCount > 0) add("albums" to stringResource(R.string.tab_albums) + " " + p.albumsCount)
                if (p.singlesCount > 0) add("singles" to stringResource(R.string.tab_singles) + " " + p.singlesCount)
                add("tracks" to stringResource(R.string.tab_tracks) + " " + p.tracksCount)
            }
            SegTabs(
                labels = tabs.map { it.second },
                selected = tabs.indexOfFirst { it.first == p.tab }.coerceAtLeast(0),
                onSelect = { vm.openTab(tabs[it].first) },
                modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
            )
        }

        if (p == null) {
            if (loading) {
                Box(Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(28.dp))
                }
            } else if (error.isNotBlank()) {
                Text(error, color = Pal.dim, fontSize = 14.sp, modifier = Modifier.padding(20.dp))
            }
        } else if (p.albums.isEmpty() && p.tracks.isEmpty()) {
            Text(stringResource(R.string.nothing_found), color = Pal.dim, fontSize = 14.sp, modifier = Modifier.padding(20.dp))
        } else {
            LazyColumn(Modifier.fillMaxSize(), state = listState, contentPadding = PaddingValues(bottom = 24.dp)) {
                items(p.albums, key = { "a" + it.id + it.title }) { a ->
                    AlbumRow(
                        a = a, launching = launching == "c:${a.id}",
                        onOpen = { if (a.id.isBlank()) vm.openAlbumByName(a.title) else vm.openAlbumOf(a) },
                        onPlay = if (a.id.isBlank()) null else ({ vm.playCard(frame.site, "album", a.id, a.title) }),
                    )
                }
                items(p.tracks, key = { "t" + it.id }) { t ->
                    HitRow(
                        site = frame.site, t = t, launching = launching == "s:${t.id}",
                        onPlay = { vm.playOpenTrack(t) },
                        onDownload = { vm.askDownload(hitTarget(frame.site, t)) },
                    )
                }
                if (more) item(key = "more") { MoreButton(loading) { vm.openMore() } }
            }
        }
    }
}

@Composable
private fun AlbumRow(a: OpenAlbum, launching: Boolean, onOpen: () -> Unit, onPlay: (() -> Unit)?) {
    TrackRow(
        title = a.title,
        subtitle = listOf(a.year, if (a.nb > 0) "${a.nb}" else "").filter { it.isNotBlank() }.joinToString(" · "),
        cover = a.cover, seed = a.title + a.year, current = false,
        onClick = onOpen,
    ) {
        if (onPlay != null) {
            IconButton(onClick = onPlay, modifier = Modifier.size(40.dp)) {
                if (launching) CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                else Icon(Icons.Rounded.PlayArrow, null, tint = Pal.text, modifier = Modifier.size(26.dp))
            }
        }
    }
}
