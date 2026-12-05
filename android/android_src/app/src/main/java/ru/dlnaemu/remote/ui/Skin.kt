package ru.dlnaemu.remote.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.LocalTextStyle
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * Скин приложения — как скины веб-панели: экраны и логика те же, меняется только оформление.
 * Скин приходит с сервера (папка mobile_skins/<id>/: skin.json + шрифты/картинки), кэшируется в телефоне
 * (см. data/SkinStore) и подменяет палитру Pal, скругления, «металлические» кнопки, LCD-заголовки и шрифты.
 */
data class SkinTheme(
    val id: String = "default",
    val version: String = "",
    val name: String = "Default",
    // ---- палитра (те же роли, что у Pal) ----
    val bg: Color = Color(0xFF141414),
    val nav: Color = Color(0xFF1A1A1A),
    val card: Color = Color(0xFF212121),
    val card2: Color = Color(0xFF2A2A2A),
    val stroke: Color = Color(0xFF383838),
    val text: Color = Color(0xFFF3F3F3),
    val dim: Color = Color(0xFF9B9B9B),
    val accent: Color = Color(0xFFF2F2F2),
    val accentDark: Color = Color(0xFF3A3A3A),
    val onAccent: Color = Color(0xFF0A0A0A),
    // ---- «железо»: LCD, объёмные рамки, металл ----
    val lcd: Color = Color(0xFFF2F2F2),
    val lcdDim: Color = Color(0xFF9B9B9B),
    val lcdBg: Color = Color(0xFF000000),
    val hi: Color = Color(0xFF5A5A5A),
    val lo: Color = Color(0xFF0A0A0A),
    /** Градиент «металла» сверху вниз (кнопки, панель вкладок, мини-плеер). Пусто — плоские цвета. */
    val chrome: List<Color> = emptyList(),
    /** Цвет значков/текста на металлических кнопках. */
    val onChrome: Color = Color(0xFFFFFFFF),
    /** Полоски заголовка окна (как у Winamp): два цвета, чередуются через 1 dp. Пусто — без полосок. */
    val groove: List<Color> = emptyList(),
    // ---- форма и поведение ----
    /** Множитель скруглений: 1 — как задумано в приложении, 0 — прямые углы. */
    val radius: Float = 1f,
    /** Объёмные рамки 3D (светлый верх-лево, тёмный низ-право) вместо плоской обводки. */
    val bevel: Boolean = false,
    /** Название трека и время — моноширинным «LCD» на чёрной вставке. */
    val lcdTitles: Boolean = false,
    /** Свечение LCD-текста. */
    val glow: Boolean = false,
    /** Заголовки экранов и разделов — ПРОПИСНЫМИ. */
    val upper: Boolean = false,
    /** Светлый скин: тёмные значки строки состояния, светлая схема Material (диалоги, поля). */
    val light: Boolean = false,
    /** Фон экранов — вертикальный градиент сверху вниз; пусто — сплошной bg. */
    val bgGradient: List<Color> = emptyList(),
    val sans: FontFamily = FontFamily.Default,
    val mono: FontFamily = FontFamily.Monospace,
) {
    val hasChrome: Boolean get() = chrome.size >= 2

    companion object {
        val DEFAULT = SkinTheme()

        private fun color(o: JSONObject?, k: String, def: Color): Color {
            val s = o?.optString(k, "")?.trim().orEmpty()
            return parseColor(s) ?: def
        }

        fun parseColor(s: String): Color? {
            if (!s.startsWith("#")) return null
            val h = s.substring(1)
            return try {
                when (h.length) {
                    3 -> Color(("ff" + h.map { "$it$it" }.joinToString("")).toLong(16))
                    6 -> Color(("ff$h").toLong(16))
                    8 -> Color(h.toLong(16))      // #AARRGGBB
                    else -> null
                }
            } catch (_: NumberFormatException) {
                null
            }
        }

        private fun colors(a: JSONArray?): List<Color> {
            if (a == null) return emptyList()
            return (0 until a.length()).mapNotNull { parseColor(a.optString(it, "")) }
        }

        private fun font(spec: String, dir: File?, def: FontFamily): FontFamily = when (spec.trim().lowercase()) {
            "" -> def
            "sans", "sans-serif", "default" -> FontFamily.SansSerif
            "serif" -> FontFamily.Serif
            "mono", "monospace" -> FontFamily.Monospace
            "cursive" -> FontFamily.Cursive
            else -> {
                // файл шрифта из папки скина (fonts/x.ttf)
                val f = if (dir != null && !spec.contains("..")) File(dir, spec.trim()) else null
                if (f != null && f.isFile) {
                    try {
                        FontFamily(Font(f))
                    } catch (_: Exception) {
                        def
                    }
                } else def
            }
        }

        /** skin.json скина → тема. [dir] — папка распакованного скина (для шрифтов). */
        fun fromJson(id: String, version: String, o: JSONObject, dir: File?): SkinTheme {
            val t = o.optJSONObject("theme") ?: JSONObject()
            val c = t.optJSONObject("colors")
            val d = DEFAULT
            val accent = color(c, "accent", d.accent)
            val f = t.optJSONObject("fonts")
            return SkinTheme(
                id = id, version = version, name = o.optString("name", id),
                bg = color(c, "bg", d.bg), nav = color(c, "nav", d.nav),
                card = color(c, "card", d.card), card2 = color(c, "card2", d.card2),
                stroke = color(c, "stroke", d.stroke), text = color(c, "text", d.text), dim = color(c, "dim", d.dim),
                accent = accent, accentDark = color(c, "accentDark", d.accentDark), onAccent = color(c, "onAccent", d.onAccent),
                lcd = color(c, "lcd", accent), lcdDim = color(c, "lcdDim", d.dim), lcdBg = color(c, "lcdBg", d.lcdBg),
                hi = color(c, "hi", d.hi), lo = color(c, "lo", d.lo),
                chrome = colors(c?.optJSONArray("chrome")),
                onChrome = color(c, "onChrome", d.onChrome),
                groove = colors(c?.optJSONArray("groove")),
                radius = t.optDouble("radius", 1.0).toFloat().coerceIn(0f, 3f),
                bevel = t.optBoolean("bevel", false),
                lcdTitles = t.optBoolean("lcdTitles", false),
                glow = t.optBoolean("glow", false),
                upper = t.optBoolean("uppercase", false),
                light = t.optBoolean("light", false),
                bgGradient = colors(c?.optJSONArray("bgGradient")),
                sans = font(f?.optString("sans", "").orEmpty(), dir, d.sans),
                mono = font(f?.optString("mono", "").orEmpty(), dir, d.mono),
            )
        }
    }
}

/** Текущий скин. Чтение в композиции подписывает экран — смена скина перерисовывает всё сразу. */
object Skin {
    var cur by mutableStateOf(SkinTheme.DEFAULT)
        private set

    fun apply(t: SkinTheme) {
        cur = t
    }
}

// ============================================================================ форма

/** Вместо RoundedCornerShape(N.dp): скругление по скину (у Winamp — прямые углы). */
fun skinShape(r: Int): RoundedCornerShape = skinShape(r.dp)

fun skinShape(r: Dp): RoundedCornerShape = RoundedCornerShape(r * Skin.cur.radius)

/** Вместо CircleShape: у квадратных скинов круглые кнопки становятся прямоугольными. */
val skinCircle: RoundedCornerShape
    get() = if (Skin.cur.radius <= 0f) RoundedCornerShape(0.dp) else CircleShape

// ============================================================================ рамки и металл

/** Объёмная рамка: raised — выпуклая (кнопка), иначе вдавленная (LCD, нажатая/выбранная кнопка). */
fun Modifier.bevel(raised: Boolean = true, width: Dp = 1.dp): Modifier = drawWithContent {
    drawContent()
    val s = Skin.cur
    // целые пиксели: полупиксельные линии сглаживаются и выглядят «мыльно»
    val w = kotlin.math.round(width.toPx()).coerceAtLeast(1f)
    val W = kotlin.math.floor(size.width)
    val H = kotlin.math.floor(size.height)
    val tl = if (raised) s.hi else s.lo
    val br = if (raised) s.lo else s.hi
    drawRect(tl, Offset(0f, 0f), Size(W, w))
    drawRect(tl, Offset(0f, 0f), Size(w, H))
    drawRect(br, Offset(0f, H - w), Size(W, w))
    drawRect(br, Offset(W - w, 0f), Size(w, H))
}

/** Объёмная рамка уместна только у скина с bevel и почти прямыми углами (у скруглённых её срезает форма — «мыло»). */
private val bevelOk: Boolean get() = Skin.cur.bevel && Skin.cur.radius <= 0.35f

/**
 * Вместо .border(…): обычная обводка или (скин с bevel) объёмная рамка. Обводка цветом акцента = «выбрано» →
 * рамка вдавленная, как нажатая кнопка Winamp.
 */
fun Modifier.skinBorder(width: Dp, color: Color, shape: Shape): Modifier {
    val s = Skin.cur
    return if (bevelOk) bevel(raised = color != s.accent, width = width) else border(width, color, shape)
}

/** Вместо .background(Pal.green): главная кнопка — акцентная заливка или металл с объёмом. */
fun Modifier.skinPrimary(): Modifier {
    val s = Skin.cur
    if (!s.hasChrome) return background(s.accent)
    val m = background(Brush.verticalGradient(s.chrome))
    return if (bevelOk) m.bevel(true) else m
}

/** Клавиша транспорта (⏮ ⏭ 🔀 🔁): у металлических скинов — кнопка Winamp, включённая — вдавлена. */
fun Modifier.chromeKey(pressed: Boolean = false): Modifier {
    val s = Skin.cur
    if (!s.hasChrome) return this
    val g = if (pressed) s.chrome.reversed() else s.chrome
    val m = background(Brush.verticalGradient(g))
    return if (bevelOk) m.bevel(raised = !pressed) else m
}

/** Панель (вкладки, мини-плеер): металл с верхней светлой гранью или плоский цвет. */
fun Modifier.skinBar(flat: Color): Modifier {
    val s = Skin.cur
    if (!s.hasChrome) return background(flat)
    val m = background(Brush.verticalGradient(s.chrome))
    return if (bevelOk) m.bevel(true) else m
}

/** Фон экрана: градиент скина или сплошной bg. */
fun Modifier.skinScreen(): Modifier {
    val s = Skin.cur
    return if (s.bgGradient.size >= 2) background(Brush.verticalGradient(s.bgGradient)) else background(s.bg)
}

/** Чёрная LCD-вставка (у скинов без lcdTitles — ничего не делает). */
fun Modifier.lcdPanel(): Modifier {
    val s = Skin.cur
    if (!s.lcdTitles) return this
    val m = background(s.lcdBg)
    return if (bevelOk) m.bevel(false) else m
}

/** Полоски заголовка окна (Winamp): рисуются в оставшейся ширине строки. */
fun Modifier.groove(): Modifier = drawWithContent {
    drawContent()
    val g = Skin.cur.groove
    if (g.size < 2) return@drawWithContent
    val step = kotlin.math.round(1.dp.toPx()).coerceAtLeast(1f)
    val h = size.height
    var y = kotlin.math.round(h * 0.2f)
    val bottom = h * 0.8f
    var i = 0
    while (y + step <= bottom) {
        drawRect(g[i % g.size], Offset(0f, y), Size(kotlin.math.floor(size.width), step))
        y += step
        i++
    }
}

// ============================================================================ текст

/** Цвет «главного» текста трека: LCD-зелёный у Winamp, обычный у остальных. */
val skinTitleColor: Color get() = if (Skin.cur.lcdTitles) Skin.cur.lcd else Skin.cur.text
val skinSubColor: Color get() = if (Skin.cur.lcdTitles) Skin.cur.lcdDim else Skin.cur.dim

/** Стиль LCD-текста (моно, свечение) поверх текущего; у обычных скинов — текущий стиль без изменений. */
@Composable
fun lcdStyle(): TextStyle {
    val s = Skin.cur
    val base = LocalTextStyle.current
    if (!s.lcdTitles) return base
    return base.merge(
        TextStyle(
            fontFamily = s.mono,
            shadow = if (s.glow) Shadow(s.lcd.copy(alpha = 0.4f), Offset.Zero, 5f) else null,
        )
    )
}

fun skinUpper(t: String): String = if (Skin.cur.upper) t.uppercase() else t
fun lcdText(t: String): String = if (Skin.cur.lcdTitles) t.uppercase() else t


// ============================================================================ контраст на панелях

private fun lum(c: Color): Float {
    fun ch(v: Float) = if (v <= 0.03928f) v / 12.92f else Math.pow(((v + 0.055f) / 1.055f).toDouble(), 2.4).toFloat()
    return 0.2126f * ch(c.red) + 0.7152f * ch(c.green) + 0.0722f * ch(c.blue)
}

/** Контраст двух цветов по WCAG (1…21). Прозрачность не учитывается. */
fun contrast(a: Color, b: Color): Float {
    val x = lum(a)
    val y = lum(b)
    return (maxOf(x, y) + 0.05f) / (minOf(x, y) + 0.05f)
}

/** Средний цвет фона панели (вкладки, мини-плеер): середина «металла» или плоский цвет. */
fun barBg(flat: Color): Color {
    val s = Skin.cur
    return if (s.hasChrome) s.chrome[s.chrome.size / 2] else flat
}

/** Основной цвет значков/текста на панели — заведомо читаемый на её фоне. */
fun barFg(flat: Color): Color {
    val s = Skin.cur
    if (s.hasChrome) return s.onChrome
    val bg = barBg(flat)
    return if (contrast(s.text, bg) >= 3f) s.text else if (contrast(Color.White, bg) > contrast(Color.Black, bg)) Color.White else Color.Black
}

/** Выбранный значок на панели: акцент, если он читается на её фоне, иначе основной цвет панели. */
fun barOn(flat: Color): Color {
    val s = Skin.cur
    return if (contrast(s.accent, barBg(flat)) >= 2.6f) s.accent else barFg(flat)
}

/** Невыбранный значок на панели: приглушённый, но не сливается с фоном. */
fun barOff(flat: Color): Color {
    val s = Skin.cur
    val bg = barBg(flat)
    return if (!s.hasChrome && contrast(s.dim, bg) >= 2.6f) s.dim else barFg(flat).copy(alpha = 0.62f)
}
