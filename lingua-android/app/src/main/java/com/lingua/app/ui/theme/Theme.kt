package com.lingua.app.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val Brand = Color(0xFF6365DA)
val BrandSoft = Color(0xFFB18CE9)
val PageBg = Color(0xFFF6F7FB)
val CardBg = Color(0xFFFFFFFF)
val InkPrimary = Color(0xFF1C2230)
val InkMuted = Color(0xFF7A8496)
val LineSoft = Color(0xFFE9EBF3)

val PlayerBg = Color(0xFF0E1016)
val PlayerCard = Color(0xFF181C27)
val PlayerInk = Color(0xFFF3F4FA)
val PlayerMuted = Color(0xFF9098AA)

private val LightColors = lightColorScheme(
    primary = Brand,
    secondary = BrandSoft,
    background = PageBg,
    surface = CardBg,
    surfaceVariant = Color(0xFFF0F1F8),
    onPrimary = Color.White,
    onSurface = InkPrimary,
    onSurfaceVariant = InkMuted,
    outline = LineSoft
)

val DarkPlayerColors = darkColorScheme(
    primary = Color(0xFF9A9DF5),
    secondary = BrandSoft,
    background = PlayerBg,
    surface = PlayerCard,
    surfaceVariant = Color(0xFF22273A),
    onPrimary = Color(0xFF10121A),
    onSurface = PlayerInk,
    onSurfaceVariant = PlayerMuted,
    outline = Color(0xFF30364A)
)

/** 贡献格：按「离每日目标多远」分档；达到或超过目标是实心深色，一眼可数。 */
fun heatColor(seconds: Long, goalSeconds: Long): Color {
    if (seconds <= 0L) return Color(0xFFEEF0F6)
    val ratio = seconds.toFloat() / goalSeconds.coerceAtLeast(600L).toFloat()
    return when {
        ratio < 1f / 3f -> Color(0xFFE3E5FA)
        ratio < 2f / 3f -> Color(0xFFC4C8F5)
        ratio < 1f -> Color(0xFF9EA3EC)
        else -> Color(0xFF4B50C8)
    }
}

@Composable
fun LinguaTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = LightColors,
        typography = Typography(),
        content = content
    )
}
