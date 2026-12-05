package ru.dlnaemu.remote.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.PhoneAndroid
import androidx.compose.material.icons.rounded.Storage
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import ru.dlnaemu.remote.R
import ru.dlnaemu.remote.RemoteViewModel
import ru.dlnaemu.remote.data.DlInfo
import ru.dlnaemu.remote.data.DlTarget

/**
 * Диалог «Скачать»: на телефон или в хранилище сервера (папка из Настроек → Загрузки на сервере).
 * Появляется только если папка на сервере задана; иначе кнопка «Скачать» сразу качает на телефон.
 */
@Composable
fun DownloadDialog(vm: RemoteViewModel) {
    val ask by vm.dlAsk.collectAsStateWithLifecycle()
    val (target, info) = ask ?: return
    val formats = info.formats[target.site].orEmpty()
    var fmt by remember(target) { mutableStateOf(formats.firstOrNull()?.first.orEmpty()) }

    AlertDialog(
        onDismissRequest = { vm.dismissDownload() },
        containerColor = Pal.card,
        title = {
            Column {
                Text(stringResource(R.string.dl_title), color = Pal.text, fontWeight = FontWeight.SemiBold)
                Text(
                    listOf(target.artist, target.title).filter { it.isNotBlank() }.joinToString(" — "),
                    color = Pal.dim, fontSize = 13.sp, maxLines = 2,
                )
            }
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                if (formats.size > 1) {
                    Text(stringResource(R.string.dl_format), color = Pal.dim, fontSize = 12.sp)
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        items(formats, key = { it.first }) { f ->
                            val sel = f.first == fmt
                            Box(
                                Modifier
                                    .clip(skinShape(10))
                                    .background(if (sel) Pal.greenDark else Pal.bg)
                                    .skinBorder(1.dp, if (sel) Pal.green else Pal.stroke, skinShape(10))
                                    .clickable { fmt = f.first }
                                    .padding(horizontal = 12.dp, vertical = 7.dp),
                            ) { Text(f.second, color = if (sel) Pal.green else Pal.text, fontSize = 13.sp) }
                        }
                    }
                }
                DlOption(
                    Icons.Rounded.PhoneAndroid, stringResource(R.string.dl_to_phone),
                    stringResource(R.string.dl_to_phone_sub),
                ) { vm.downloadToPhone(target, fmt) }
                DlOption(
                    Icons.Rounded.Storage, stringResource(R.string.dl_to_server),
                    info.dir.ifBlank { stringResource(R.string.dl_to_server_sub) },
                ) { vm.downloadToServer(target, fmt) }
            }
        },
        confirmButton = {},
        dismissButton = {
            TextButton(onClick = { vm.dismissDownload() }) { Text(stringResource(R.string.cancel), color = Pal.dim) }
        },
    )
}

@Composable
private fun DlOption(icon: androidx.compose.ui.graphics.vector.ImageVector, title: String, sub: String, onClick: () -> Unit) {
    val shape = skinShape(14)
    Row(
        Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(Pal.bg)
            .skinBorder(1.dp, Pal.stroke, shape)
            .clickable(onClick = onClick)
            .padding(14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, tint = Pal.text, modifier = Modifier.size(26.dp))
        Column(Modifier.weight(1f).padding(start = 14.dp)) {
            Text(title, color = Pal.text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
            Text(sub, color = Pal.dim, fontSize = 12.sp, maxLines = 2)
        }
    }
}

/** Иконка «Скачать» для строки трека. */
@Composable
fun DownloadIcon(onClick: () -> Unit) {
    androidx.compose.material3.IconButton(onClick = onClick, modifier = Modifier.size(40.dp)) {
        Icon(Icons.Rounded.Download, stringResource(R.string.dl_button), tint = Pal.dim, modifier = Modifier.size(22.dp))
    }
}
