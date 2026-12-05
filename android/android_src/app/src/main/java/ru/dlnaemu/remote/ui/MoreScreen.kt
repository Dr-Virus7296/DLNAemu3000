package ru.dlnaemu.remote.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.QueueMusic
import androidx.compose.material.icons.rounded.BarChart
import androidx.compose.material.icons.rounded.Dashboard
import androidx.compose.material.icons.rounded.Radio
import androidx.compose.material.icons.rounded.Palette
import androidx.compose.material.icons.rounded.RestartAlt
import androidx.compose.material.icons.rounded.Sensors
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material.icons.rounded.Usb
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import ru.dlnaemu.remote.R
import ru.dlnaemu.remote.RemoteViewModel

private class Section(val path: String, val title: Int, val icon: ImageVector, val sub: Int = 0)

private val musicSections = listOf(
    Section("/radio-history", R.string.sec_rotation, Icons.Rounded.Sensors),
    Section("/stats", R.string.sec_stats, Icons.Rounded.BarChart),
    Section("/favorites", R.string.sec_favorites, Icons.Rounded.Star),
    Section("/current", R.string.sec_current, Icons.AutoMirrored.Rounded.QueueMusic),
    Section("/radio", R.string.sec_radio_edit, Icons.Rounded.Radio),
    Section("/usb", R.string.sec_usb, Icons.Rounded.Usb),
)

private val systemSections = listOf(
    Section("/", R.string.sec_status, Icons.Rounded.Dashboard),
    Section("/settings", R.string.sec_server, Icons.Rounded.Settings),
    Section("/logs", R.string.sec_console, Icons.Rounded.Terminal),
)

/** Вкладка с шестерёнкой: все разделы веб-панели (в WebView), перезапуск сервера и настройки самого приложения. */
@Composable
fun MoreScreen(vm: RemoteViewModel) {
    val now by vm.now.collectAsStateWithLifecycle()
    val url by vm.serverUrl.collectAsStateWithLifecycle()
    var web by rememberSaveable { mutableStateOf("") }
    var webTitle by rememberSaveable { mutableStateOf(0) }
    var appSettings by rememberSaveable { mutableStateOf(url.isBlank()) }
    var confirm by remember { mutableStateOf(false) }
    val pending by vm.pendingWeb.collectAsStateWithLifecycle()
    val rxs by vm.receivers.collectAsStateWithLifecycle()
    // шестерёнка на плеере: сразу страница настроек этого ресивера
    LaunchedEffect(pending) {
        if (pending.isNotBlank()) {
            webTitle = R.string.sec_receiver
            web = pending
            vm.pendingWeb.value = ""
        }
    }

    if (web.isNotBlank()) {
        WebScreen(vm.webBase(), web, stringResource(webTitle)) { web = "" }
        return
    }
    if (appSettings && url.isNotBlank()) {
        BackHandler(enabled = true) { appSettings = false }
        Column(Modifier.fillMaxSize()) {
            Row(Modifier.fillMaxWidth().padding(start = 16.dp, top = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                BackBtn(stringResource(R.string.back)) { appSettings = false }
            }
            SettingsScreen(vm)
        }
        return
    }
    if (url.isBlank()) {
        SettingsScreen(vm)
        return
    }

    val receiverPath = when (now.brand.lowercase()) {
        "yamaha" -> "/yamaha"
        "pioneer" -> "/pioneer"
        "denon", "marantz" -> "/denon"
        else -> "/onkyo"
    }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(bottom = 24.dp)) {
        ScreenHeader(stringResource(R.string.tab_settings))

        // скины и «где играть» — сразу наверху, чтобы не искать в самом низу
        SectionLabel(stringResource(R.string.more_app))
        FolderRow(
            title = stringResource(R.string.skin_section),
            subtitle = stringResource(R.string.skin_entry_sub, Skin.cur.name),
            icon = Icons.Rounded.Palette,
            onClick = { appSettings = true },
        )

        SectionLabel(stringResource(R.string.more_receiver))
        if (rxs.size > 1) {
            // несколько ресиверов — у каждого свои настройки
            rxs.forEach { r ->
                FolderRow(
                    title = stringResource(R.string.sec_receiver_named, r.label),
                    subtitle = stringResource(R.string.sec_receiver_sub),
                    icon = Icons.Rounded.Tune,
                    onClick = { webTitle = R.string.sec_receiver; web = "/" + r.id },
                )
            }
        } else {
            FolderRow(
                title = stringResource(R.string.sec_receiver),
                subtitle = stringResource(R.string.sec_receiver_sub),
                icon = Icons.Rounded.Tune,
                onClick = { webTitle = R.string.sec_receiver; web = rxs.firstOrNull()?.let { "/" + it.id } ?: receiverPath },
            )
        }

        SectionLabel(stringResource(R.string.more_music))
        musicSections.forEach { s ->
            FolderRow(title = stringResource(s.title), icon = s.icon, onClick = { webTitle = s.title; web = s.path })
        }

        SectionLabel(stringResource(R.string.more_system))
        systemSections.forEach { s ->
            FolderRow(title = stringResource(s.title), icon = s.icon, onClick = { webTitle = s.title; web = s.path })
        }
        FolderRow(
            title = stringResource(R.string.restart_server),
            subtitle = stringResource(R.string.restart_sub),
            icon = Icons.Rounded.RestartAlt,
            onClick = { confirm = true },
        )
        FolderRow(
            title = stringResource(R.string.app_settings),
            subtitle = stringResource(R.string.app_settings_sub),
            icon = Icons.Rounded.Settings,
            onClick = { appSettings = true },
        )
    }

    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            containerColor = Pal.card,
            title = { Text(stringResource(R.string.restart_server), color = Pal.text) },
            text = { Text(stringResource(R.string.restart_confirm), color = Pal.dim) },
            confirmButton = {
                TextButton(onClick = { confirm = false; vm.restartServer() }) {
                    Text(stringResource(R.string.restart), color = Pal.green)
                }
            },
            dismissButton = {
                TextButton(onClick = { confirm = false }) { Text(stringResource(R.string.cancel), color = Pal.dim) }
            },
        )
    }
}
