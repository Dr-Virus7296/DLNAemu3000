package ru.dlnaemu.remote.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.basicMarquee
import androidx.compose.foundation.border
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Sensors
import androidx.compose.material.icons.rounded.Shuffle
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.produceState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.res.painterResource
import ru.dlnaemu.remote.R
import coil.compose.AsyncImage
import kotlinx.coroutines.delay
import ru.dlnaemu.remote.data.NowState

private class ArtPal(val bg: Color, val big: Color, val small: Color)

private val arts = listOf(
    ArtPal(Color(0xFF2B2B2B), Color(0xFFD6D6D6), Color(0xFF8C8C8C)),   // светлый
    ArtPal(Color(0xFF333333), Color(0xFFB8B8B8), Color(0xFF787878)),   // серый
    ArtPal(Color(0xFF252525), Color(0xFFEAEAEA), Color(0xFF9C9C9C)),   // почти белый
    ArtPal(Color(0xFF303030), Color(0xFFA4A4A4), Color(0xFF6A6A6A)),   // средний
    ArtPal(Color(0xFF2A2A2A), Color(0xFFF4F4F4), Color(0xFF5C5C5C)),   // контрастный
)

/** Обложка по умолчанию — логотип приложения (радио — значок вещания). */
@Composable
fun GenArt(seed: String, modifier: Modifier = Modifier, radio: Boolean = false) {
    if (radio) {
        Box(modifier.background(Pal.card2), contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Sensors, null, tint = Pal.dim, modifier = Modifier.fillMaxSize(0.34f))
        }
        return
    }
    // нет обложки — логотип DLNA-EMU 3000 (облако-стриминг поверх «DLNA-сервера»)
    Image(painterResource(R.drawable.ic_logo_cover), null, modifier, contentScale = ContentScale.Crop)
}

/** Превращает ссылку обложки от сервера в адрес, доступный приложению (обложки сервера идут через порт API). */
val LocalCoverUrl = staticCompositionLocalOf<(String) -> String> { { it } }

/** Обложка: картинка по ссылке поверх GenArt (пока грузится / если ссылки нет — виден GenArt). */
@Composable
fun Cover(url: String, seed: String, modifier: Modifier = Modifier, radio: Boolean = false, corner: Dp = 14.dp,
          big: Boolean = false) {
    val resolve = LocalCoverUrl.current
    // миниатюрам — обычная обложка (sm=1: она уже в кэше сервера и приходит сразу), крупная — только большой картинке
    val real = if (url.isBlank()) "" else resolve(url).let { u ->
        if (!big && u.contains("/app/v1/cover?")) "$u&sm=1" else u
    }
    Box(modifier.clip(skinShape(corner))) {
        GenArt(seed, Modifier.fillMaxSize(), radio)
        if (real.isNotBlank()) {
            AsyncImage(
                model = real,
                contentDescription = null,
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize(),
            )
        }
    }
}

@Composable
fun SquareBtn(
    icon: ImageVector,
    desc: String?,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    size: Dp = 48.dp,
    tint: Color = Pal.text,
) {
    val shape = skinShape(14)
    Box(
        modifier
            .size(size)
            .clip(shape)
            .background(Pal.card)
            .skinBorder(1.dp, Pal.stroke, shape)
            .clickable(onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Icon(icon, desc, tint = tint, modifier = Modifier.size(22.dp))
    }
}

@Composable
fun PlayCircle(playing: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier, size: Dp = 56.dp, busy: Boolean = false) {
    Box(
        modifier
            .size(size)
            .clip(skinCircle)
            .skinPrimary()
            .clickable(onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        if (busy) {
            CircularProgressIndicator(color = Pal.onGreen, strokeWidth = 2.dp, modifier = Modifier.size(size * 0.4f))
        } else {
            Icon(
                if (playing) Icons.Rounded.Pause else Icons.Rounded.PlayArrow, null,
                tint = Pal.onGreen, modifier = Modifier.size(size * 0.5f),
            )
        }
    }
}

/** «Your library»: последнее слово — зелёным. */
@Composable
fun ScreenHeader(title: String, trailing: @Composable (() -> Unit)? = null) {
    val title = skinUpper(title)
    val i = title.lastIndexOf(' ')
    val text = buildAnnotatedString {
        if (i > 0) {
            withStyle(SpanStyle(color = Pal.text)) { append(title.substring(0, i + 1)) }
            withStyle(SpanStyle(color = Pal.green)) { append(title.substring(i + 1)) }
        } else {
            withStyle(SpanStyle(color = Pal.green)) { append(title) }
        }
    }
    Row(
        Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 20.dp, bottom = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (Skin.cur.groove.size >= 2) {
            // заголовок окна Winamp: надпись + полоски до края
            Text(text, fontSize = 22.sp, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.width(10.dp))
            Box(Modifier.weight(1f).height(18.dp).groove())
            if (trailing != null) Spacer(Modifier.width(10.dp))
        } else {
            Text(text, fontSize = 30.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        trailing?.invoke()
    }
}

@Composable
fun SectionLabel(text: String, modifier: Modifier = Modifier) {
    if (Skin.cur.groove.size >= 2) {
        Row(
            modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 16.dp, bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(Modifier.width(14.dp).height(12.dp).groove())
            Text(
                text.uppercase(), color = Pal.dim, fontSize = 12.sp, fontWeight = FontWeight.Bold, letterSpacing = 1.2.sp,
                modifier = Modifier.padding(horizontal = 8.dp),
            )
            Box(Modifier.weight(1f).height(12.dp).groove())
        }
        return
    }
    Text(
        text.uppercase(), color = Pal.dim, fontSize = 12.sp, fontWeight = FontWeight.Medium, letterSpacing = 1.2.sp,
        modifier = modifier.padding(start = 20.dp, end = 20.dp, top = 16.dp, bottom = 8.dp),
    )
}

/** Строка списка: номер/обложка, название, подпись, справа — произвольное содержимое. Текущая — подсвечена. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun TrackRow(
    title: String,
    subtitle: String,
    cover: String,
    seed: String,
    current: Boolean,
    modifier: Modifier = Modifier,
    index: Int? = null,
    radio: Boolean = false,
    onLongClick: (() -> Unit)? = null,
    onClick: () -> Unit,
    trailing: @Composable () -> Unit = {},
) {
    val shape = skinShape(14)
    Row(
        modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 2.dp)
            .clip(shape)
            .background(if (current) Pal.greenDark else Color.Transparent)
            .combinedClickable(onClick = onClick, onLongClick = onLongClick)
            .padding(horizontal = 8.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (index != null) {
            Text(index.toString(), color = Pal.dim, fontSize = 13.sp, modifier = Modifier.padding(end = 10.dp).size(width = 22.dp, height = 18.dp))
        }
        Cover(cover, seed, Modifier.size(48.dp), radio = radio, corner = 10.dp)
        Column(Modifier.weight(1f).padding(horizontal = 12.dp)) {
            Text(title, color = if (current) Pal.green else Pal.text, fontSize = 15.sp, fontWeight = FontWeight.Medium, maxLines = 3, overflow = TextOverflow.Ellipsis)
            if (subtitle.isNotBlank()) {
                Text(subtitle, color = Pal.dim, fontSize = 13.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        trailing()
    }
}

/** Ticker: «сейчас» в мс, обновляется дважды в секунду, пока active. Нужен для плавной полосы времени. */
@Composable
fun rememberNowMs(active: Boolean): State<Long> = produceState(initialValue = android.os.SystemClock.elapsedRealtime(), active) {
    while (active) {
        value = android.os.SystemClock.elapsedRealtime()
        delay(500)
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun MiniPlayer(s: NowState, nowMs: Long, onOpen: () -> Unit, onToggle: () -> Unit, onShuffle: () -> Unit) {
    val dur = s.dur
    val pos = s.position(nowMs)
    Column(Modifier.fillMaxWidth().skinBar(Pal.card)) {
        Box(Modifier.fillMaxWidth().height(2.dp).background(Pal.stroke)) {
            if (dur != null && dur > 0 && pos != null) {
                Box(Modifier.fillMaxWidth((pos / dur).coerceIn(0f, 1f)).fillMaxHeight().background(SolidColor(Pal.green)))
            }
        }
        Row(
            Modifier.fillMaxWidth().clickable(onClick = onOpen).padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Cover(s.cover, s.title, Modifier.size(48.dp), corner = 10.dp)
            Column(Modifier.weight(1f).padding(horizontal = 12.dp).lcdPanel().padding(horizontal = if (Skin.cur.lcdTitles) 8.dp else 0.dp, vertical = if (Skin.cur.lcdTitles) 4.dp else 0.dp)) {
                // бегущая строка: длинное название прокручивается по кругу, а не обрезается
                val lcd = Skin.cur.lcdTitles
                Text(
                    lcdText(s.title), color = if (lcd) skinTitleColor else barFg(Pal.card), fontSize = if (Skin.cur.lcdTitles) 14.sp else 16.sp,
                    fontWeight = FontWeight.Medium, maxLines = 1, style = lcdStyle(),
                    modifier = Modifier.basicMarquee(iterations = Int.MAX_VALUE, initialDelayMillis = 1200),
                )
                Text(
                    s.artist.ifBlank { s.source }, color = if (lcd) skinSubColor else barOff(Pal.card), fontSize = 13.sp, maxLines = 1, style = lcdStyle(),
                    modifier = Modifier.basicMarquee(iterations = Int.MAX_VALUE, initialDelayMillis = 2000),
                )
            }
            if (s.canShuffleRepeat) {
                IconButton(onClick = onShuffle) {
                    Icon(Icons.Rounded.Shuffle, null, tint = if (s.shuffleOn) barOn(Pal.card) else barOff(Pal.card))
                }
            }
            PlayCircle(s.isPlaying, onToggle, size = 56.dp)
        }
    }
}
