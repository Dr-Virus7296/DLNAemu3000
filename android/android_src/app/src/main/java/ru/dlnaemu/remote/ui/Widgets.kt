package ru.dlnaemu.remote.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** Переключатель вкладок внутри экрана («Текст / О музыке»). */
@Composable
fun SegTabs(labels: List<String>, selected: Int, onSelect: (Int) -> Unit, modifier: Modifier = Modifier) {
    val shape = skinShape(16)
    Row(
        modifier
            .fillMaxWidth()
            .clip(shape)
            .background(Pal.card)
            .skinBorder(1.dp, Pal.stroke, shape)
            .padding(4.dp),
    ) {
        labels.forEachIndexed { i, l ->
            val sel = i == selected
            Box(
                Modifier
                    .weight(1f)
                    .height(40.dp)
                    .clip(skinShape(12))
                    .background(if (sel) Pal.greenDark else Color.Transparent)
                    .clickable { onSelect(i) },
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    l, color = if (sel) Pal.green else Pal.dim, fontSize = if (labels.size > 2) 13.sp else 14.sp,
                    fontWeight = FontWeight.SemiBold, maxLines = 1,
                    overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                    modifier = Modifier.padding(horizontal = 6.dp),
                )
            }
        }
    }
}

@Composable
fun CenterLoading(modifier: Modifier = Modifier) {
    Box(modifier.fillMaxWidth().padding(32.dp), contentAlignment = Alignment.Center) {
        CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(28.dp))
    }
}

/** Сообщение об ошибке / пустом списке; [action] — необязательная зелёная кнопка («Повторить»). */
@Composable
fun MessageBlock(text: String, action: String? = null, onAction: () -> Unit = {}) {
    Column(
        Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(text, color = Pal.dim, fontSize = 15.sp, textAlign = TextAlign.Center)
        if (action != null) {
            Spacer(Modifier.height(14.dp))
            Box(
                Modifier
                    .clip(skinShape(14))
                    .skinPrimary()
                    .clickable(onClick = onAction)
                    .padding(horizontal = 22.dp, vertical = 11.dp),
            ) { Text(action, color = Pal.onGreen, fontWeight = FontWeight.SemiBold) }
        }
    }
}

/** Кнопка «назад» в закруглённом квадрате — левый верхний угол экранов-подборок. */
@Composable
fun BackBtn(desc: String, onClick: () -> Unit) {
    SquareBtn(Icons.AutoMirrored.Rounded.ArrowBack, desc, onClick, size = 52.dp)
}

/** Строка действий как на экране альбома: широкая зелёная кнопка «Играть/Пауза» и квадратные кнопки справа. */
@Composable
fun ActionRow(
    playing: Boolean,
    label: String,
    onMain: () -> Unit,
    modifier: Modifier = Modifier,
    extras: @Composable RowScope.() -> Unit = {},
) {
    Row(modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        Row(
            Modifier
                .weight(1f)
                .height(52.dp)
                .clip(skinShape(16))
                .skinPrimary()
                .clickable(onClick = onMain),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.Center,
        ) {
            Icon(if (playing) Icons.Rounded.Pause else Icons.Rounded.PlayArrow, null, tint = Pal.onGreen)
            Spacer(Modifier.size(8.dp))
            Text(label, color = Pal.onGreen, fontWeight = FontWeight.SemiBold, fontSize = 16.sp)
        }
        extras()
    }
}

/** Строка папки / раздела: значок в квадрате, название, стрелка. */
@Composable
fun FolderRow(
    title: String,
    subtitle: String = "",
    icon: ImageVector = Icons.Rounded.Folder,
    onClick: () -> Unit,
    trailing: @Composable () -> Unit = {
        Icon(Icons.Rounded.ChevronRight, null, tint = Pal.dim, modifier = Modifier.size(22.dp))
    },
) {
    Row(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 4.dp)
            .clip(skinShape(16))
            .background(Pal.card)
            .clickable(onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            Modifier.size(42.dp).clip(skinShape(12)).background(Pal.card2),
            contentAlignment = Alignment.Center,
        ) { Icon(icon, null, tint = Pal.green, modifier = Modifier.size(22.dp)) }
        Column(Modifier.weight(1f).padding(horizontal = 14.dp)) {
            Text(title, color = Pal.text, fontSize = 15.sp, fontWeight = FontWeight.Medium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (subtitle.isNotBlank()) {
                Text(subtitle, color = Pal.dim, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        trailing()
    }
}

/** Крупный заголовок блока внутри экрана («О музыке»). */
@Composable
fun BlockTitle(text: String, modifier: Modifier = Modifier) {
    Text(
        text, color = Pal.text, fontSize = 20.sp, fontWeight = FontWeight.SemiBold,
        modifier = modifier.padding(horizontal = 20.dp, vertical = 10.dp),
    )
}
