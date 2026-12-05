package ru.dlnaemu.remote.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.QueueMusic
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material3.Icon
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import ru.dlnaemu.remote.R
import ru.dlnaemu.remote.RemoteViewModel

enum class Tab(val icon: ImageVector, val label: Int) {
    NOW(Icons.Rounded.MusicNote, R.string.tab_now),
    LIBRARY(Icons.Rounded.Folder, R.string.tab_library),
    SEARCH(Icons.Rounded.Search, R.string.tab_search),
    QUEUE(Icons.AutoMirrored.Rounded.QueueMusic, R.string.tab_queue),
    SETTINGS(Icons.Rounded.Settings, R.string.tab_settings),
}

@Composable
fun RemoteApp(vm: RemoteViewModel) {
    val now by vm.now.collectAsStateWithLifecycle()
    val url by vm.serverUrl.collectAsStateWithLifecycle()
    val open by vm.openPlaylist.collectAsStateWithLifecycle()
    val catActive by vm.catActive.collectAsStateWithLifecycle()
    val vtActive by vm.vtActive.collectAsStateWithLifecycle()
    val keepOn by vm.keepOn.collectAsStateWithLifecycle()
    val token by vm.token.collectAsStateWithLifecycle()
    val openStack by vm.openStack.collectAsStateWithLifecycle()
    val coverResolver = remember(url, token) { { raw: String -> vm.coverUrl(raw) } }
    var tab by rememberSaveable { mutableStateOf(if (url.isBlank()) Tab.SETTINGS else Tab.LIBRARY) }
    var presetSite by rememberSaveable { mutableStateOf("") }
    val snack = remember { SnackbarHostState() }
    val nowMs by rememberNowMs(now.isPlaying)

    val view = LocalView.current
    SideEffect { view.keepScreenOn = keepOn }
    LaunchedEffect(Unit) { vm.messages.collect { snack.showSnackbar(it) } }
    BackHandler(enabled = (open != null || catActive || vtActive) && tab == Tab.LIBRARY) {
        when {
            vtActive -> vm.vtBack()
            catActive -> vm.catBack()
            else -> vm.close()
        }
    }

    BackHandler(enabled = openStack.isNotEmpty() && tab == Tab.SEARCH) { vm.openBack() }

    CompositionLocalProvider(LocalCoverUrl provides coverResolver) {
    Column(Modifier.fillMaxSize().skinScreen()) {
        Box(Modifier.weight(1f).fillMaxWidth().statusBarsPadding()) {
            when (tab) {
                Tab.NOW -> NowPlayingScreen(vm) { tab = Tab.SETTINGS }
                Tab.LIBRARY -> {
                    val p = open
                    if (vtActive) RadioCatalogScreen(vm)
                    else if (catActive) CatalogScreen(vm)
                    else if (p != null) CollectionScreen(vm, p)
                    else LibraryScreen(
                        vm,
                        onOpenQueue = { tab = Tab.QUEUE },
                        onOpenSearch = { presetSite = it; tab = Tab.SEARCH },
                        onOpenSettings = { tab = Tab.SETTINGS },
                    )
                }
                Tab.SEARCH -> SearchScreen(vm, presetSite) { tab = Tab.SETTINGS }
                Tab.QUEUE -> QueueScreen(vm) { id -> vm.openCatalog(id); tab = Tab.LIBRARY }
                Tab.SETTINGS -> MoreScreen(vm)
            }
            SnackbarHost(snack, Modifier.align(Alignment.BottomCenter).padding(12.dp))
        }
        if (tab != Tab.NOW && now.hasTrack) {
            MiniPlayer(now, nowMs, onOpen = { tab = Tab.NOW }, onToggle = { vm.togglePlay() }, onShuffle = { vm.toggleShuffle() })
        }
        NavBar(tab) {
            if (it == tab && it == Tab.LIBRARY) {          // повторное нажатие на «Медиатеку» — вернуться в её корень
                vm.close()
                vm.closeCatalog()
                vm.closeVt()
            }
            tab = it
        }
    }
    DownloadDialog(vm)
    }
}

@Composable
private fun NavBar(current: Tab, onSelect: (Tab) -> Unit) {
    Row(
        Modifier.fillMaxWidth().skinBar(Pal.nav).navigationBarsPadding().height(64.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Tab.entries.forEach { t ->
            Box(
                Modifier.weight(1f).height(64.dp).clickable { onSelect(t) },
                contentAlignment = Alignment.Center,
            ) {
                Icon(t.icon, stringResource(t.label), tint = if (t == current) barOn(Pal.nav) else barOff(Pal.nav))
            }
        }
    }
}
