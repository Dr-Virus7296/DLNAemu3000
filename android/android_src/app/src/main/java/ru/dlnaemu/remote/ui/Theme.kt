package ru.dlnaemu.remote.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily

/**
 * Палитра приложения. Значения берутся из текущего скина (Skin.cur): поменялся скин на сервере —
 * все экраны перекрашиваются сразу, без пересборки APK.
 */
object Pal {
    val bg: Color get() = Skin.cur.bg
    val nav: Color get() = Skin.cur.nav
    val card: Color get() = Skin.cur.card
    val card2: Color get() = Skin.cur.card2
    val stroke: Color get() = Skin.cur.stroke
    val text: Color get() = Skin.cur.text
    val dim: Color get() = Skin.cur.dim
    val green: Color get() = Skin.cur.accent
    val greenDark: Color get() = Skin.cur.accentDark
    /** Текст/значки на главной кнопке: у металлических скинов — onChrome. */
    val onGreen: Color get() = if (Skin.cur.hasChrome) Skin.cur.onChrome else Skin.cur.onAccent
    /** Плоский цвет главной кнопки (для стандартных Material-кнопок). */
    val button: Color get() = if (Skin.cur.hasChrome) Skin.cur.chrome[Skin.cur.chrome.size / 2] else Skin.cur.accent
}

private fun Typography.withFont(f: FontFamily): Typography {
    if (f == FontFamily.Default) return this
    return Typography(
        displayLarge = displayLarge.copy(fontFamily = f), displayMedium = displayMedium.copy(fontFamily = f),
        displaySmall = displaySmall.copy(fontFamily = f), headlineLarge = headlineLarge.copy(fontFamily = f),
        headlineMedium = headlineMedium.copy(fontFamily = f), headlineSmall = headlineSmall.copy(fontFamily = f),
        titleLarge = titleLarge.copy(fontFamily = f), titleMedium = titleMedium.copy(fontFamily = f),
        titleSmall = titleSmall.copy(fontFamily = f), bodyLarge = bodyLarge.copy(fontFamily = f),
        bodyMedium = bodyMedium.copy(fontFamily = f), bodySmall = bodySmall.copy(fontFamily = f),
        labelLarge = labelLarge.copy(fontFamily = f), labelMedium = labelMedium.copy(fontFamily = f),
        labelSmall = labelSmall.copy(fontFamily = f),
    )
}

@Composable
fun RemoteTheme(content: @Composable () -> Unit) {
    val skin = Skin.cur
    val scheme = if (skin.light) lightColorScheme(
        primary = Pal.green, onPrimary = Pal.onGreen, background = Pal.bg, onBackground = Pal.text,
        surface = Pal.card, onSurface = Pal.text, surfaceVariant = Pal.card2, onSurfaceVariant = Pal.dim, outline = Pal.stroke,
    ) else darkColorScheme(
        primary = Pal.green, onPrimary = Pal.onGreen, background = Pal.bg, onBackground = Pal.text,
        surface = Pal.card, onSurface = Pal.text, surfaceVariant = Pal.card2, onSurfaceVariant = Pal.dim, outline = Pal.stroke,
    )
    val typography = remember(skin.sans) { Typography().withFont(skin.sans) }
    val shapes = remember(skin.radius) {
        Shapes(
            extraSmall = skinShape(4), small = skinShape(8), medium = skinShape(12),
            large = skinShape(16), extraLarge = skinShape(28),
        )
    }
    MaterialTheme(colorScheme = scheme, typography = typography, shapes = shapes, content = content)
}
