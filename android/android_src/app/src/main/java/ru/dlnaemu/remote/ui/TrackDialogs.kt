package ru.dlnaemu.remote.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.QueueMusic
import androidx.compose.material3.Icon
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import ru.dlnaemu.remote.R
import ru.dlnaemu.remote.data.CatTrack
import ru.dlnaemu.remote.data.TagEdit

/** Действия над локальным треком: править теги / удалить файл. */
@Composable
fun TrackActionsDialog(track: CatTrack, onTags: () -> Unit, onDelete: () -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = Pal.card,
        title = { Text(track.full.ifBlank { track.title }, color = Pal.text, maxLines = 2) },
        text = {
            Column {
                TextButton(onClick = onTags, modifier = Modifier.fillMaxWidth()) {
                    Text(stringResource(R.string.edit_tags), color = Pal.text)
                }
                TextButton(onClick = onDelete, modifier = Modifier.fillMaxWidth()) {
                    Text(stringResource(R.string.delete), color = Pal.text)
                }
            }
        },
        confirmButton = {},
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel), color = Pal.dim) } },
    )
}

@Composable
fun ConfirmDeleteDialog(track: CatTrack, onConfirm: () -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = Pal.card,
        title = { Text(stringResource(R.string.delete), color = Pal.text) },
        text = {
            Text(
                stringResource(R.string.delete_track_q, track.full.ifBlank { track.title }),
                color = Pal.dim,
            )
        },
        confirmButton = { TextButton(onClick = onConfirm) { Text(stringResource(R.string.delete), color = Pal.text) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel), color = Pal.dim) } },
    )
}

@Composable
fun TagEditDialog(edit: TagEdit, onSave: (Map<String, String>) -> Unit, onDismiss: () -> Unit) {
    val state = remember(edit) { mutableStateMapOf<String, String>().apply { putAll(edit.values) } }
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = Pal.card,
        title = { Text(stringResource(R.string.edit_tags), color = Pal.text) },
        text = {
            Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState())) {
                for (k in edit.keys) {
                    OutlinedTextField(
                        value = state[k].orEmpty(),
                        onValueChange = { state[k] = it },
                        label = { Text(edit.labels[k] ?: k) },
                        singleLine = k != "comment",
                        modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp),
                    )
                }
            }
        },
        confirmButton = {
            TextButton(onClick = {
                // уходят только изменённые поля — остальные теги в файле не трогаем
                onSave(edit.keys.filter { (state[it] ?: "") != (edit.values[it] ?: "") }.associateWith { state[it] ?: "" })
            }) { Text(stringResource(R.string.save), color = Pal.text) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.cancel), color = Pal.dim) } },
    )
}

/** Кнопка «♫ Плейлист» в шапке каталога локальных файлов (между названием папки и ✎). */
@Composable
fun PlaylistBtn(label: String, onClick: () -> Unit) {
    val shape = skinShape(14)
    Row(
        Modifier.height(52.dp).clip(shape).background(Pal.card).skinBorder(1.dp, Pal.stroke, shape)
            .clickable(onClick = onClick).padding(horizontal = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.QueueMusic, null, tint = Pal.text, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(8.dp))
        Text(label, color = Pal.text, fontSize = 14.sp, fontWeight = FontWeight.Medium, maxLines = 1)
    }
}
