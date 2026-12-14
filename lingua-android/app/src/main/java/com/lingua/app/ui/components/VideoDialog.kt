package com.lingua.app.ui.components

import android.view.SurfaceView
import androidx.annotation.OptIn
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.VideoSize
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.ExoPlayer
import kotlinx.coroutines.delay

/**
 * 本地视频播放：独立 ExoPlayer + SurfaceView，不抢音频播放服务的 Player。
 * 打开时由调用方暂停音频，退出后恢复；学习进度仍由音频/字幕轨负责。
 */
@OptIn(UnstableApi::class)
@Composable
fun VideoDialog(url: String, title: String, onClose: () -> Unit) {
    val context = LocalContext.current
    val player = remember(url) {
        ExoPlayer.Builder(context).build().apply {
            setMediaItem(MediaItem.fromUri(url))
            videoScalingMode = C.VIDEO_SCALING_MODE_SCALE_TO_FIT
            prepare()
            playWhenReady = true
        }
    }
    var playing by remember(url) { mutableStateOf(true) }
    var aspect by remember(url) { mutableFloatStateOf(16f / 9f) }
    var duration by remember(url) { mutableLongStateOf(0L) }
    var position by remember(url) { mutableLongStateOf(0L) }
    var dragging by remember { mutableStateOf(false) }
    var error by remember(url) { mutableStateOf<String?>(null) }

    DisposableEffect(player) {
        val listener = object : Player.Listener {
            override fun onVideoSizeChanged(videoSize: VideoSize) {
                if (videoSize.height > 0) {
                    aspect = videoSize.width.toFloat() / videoSize.height.toFloat()
                }
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                playing = isPlaying
            }

            override fun onPlaybackStateChanged(playbackState: Int) {
                if (playbackState == Player.STATE_READY) {
                    duration = player.duration.takeIf { it > 0L } ?: 0L
                }
            }

            override fun onPlayerError(playerError: PlaybackException) {
                error = playerError.message ?: "视频播放失败"
            }
        }
        player.addListener(listener)
        onDispose {
            player.removeListener(listener)
            player.clearVideoSurface()
            player.release()
        }
    }

    LaunchedEffect(player) {
        while (true) {
            if (!dragging) {
                position = player.currentPosition.coerceAtLeast(0L)
                if (duration <= 0L) {
                    duration = player.duration.takeIf { it > 0L } ?: 0L
                }
            }
            delay(500)
        }
    }

    Dialog(
        onDismissRequest = onClose,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        BoxWithConstraints(
            Modifier
                .fillMaxSize()
                .background(Color.Black)
        ) {
            val screenRatio = maxWidth.value / maxHeight.value.coerceAtLeast(1f)
            val videoWidth = if (aspect >= screenRatio) maxWidth else maxHeight * aspect
            val videoHeight = if (aspect >= screenRatio) maxWidth / aspect else maxHeight
            Box(
                Modifier
                    .align(Alignment.Center)
                    .size(videoWidth, videoHeight)
            ) {
                AndroidView(
                    factory = { ctx ->
                        SurfaceView(ctx).also { player.setVideoSurfaceView(it) }
                    },
                    update = { player.setVideoSurfaceView(it) },
                    modifier = Modifier.fillMaxSize()
                )
            }

            Row(
                Modifier
                    .fillMaxWidth()
                    .align(Alignment.TopStart)
                    .padding(12.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    title.ifBlank { "视频" },
                    color = Color.White,
                    modifier = Modifier.weight(1f)
                )
                Spacer(Modifier.width(8.dp))
                IconButton(onClick = onClose) {
                    Icon(Icons.Default.Close, "关闭", tint = Color.White)
                }
            }

            error?.let {
                Text(
                    it,
                    color = Color(0xFFFFB4AB),
                    modifier = Modifier
                        .align(Alignment.Center)
                        .padding(24.dp)
                )
            }

            IconButton(
                onClick = {
                    if (playing) player.pause() else player.play()
                    playing = !playing
                },
                modifier = Modifier
                    .align(Alignment.Center)
                    .size(58.dp)
                    .background(
                        Color.Black.copy(alpha = 0.45f),
                        shape = androidx.compose.foundation.shape.CircleShape
                    )
            ) {
                Icon(
                    if (playing) Icons.Default.Pause else Icons.Default.PlayArrow,
                    if (playing) "暂停" else "播放",
                    tint = Color.White,
                    modifier = Modifier.size(30.dp)
                )
            }

            Column(
                Modifier
                    .align(Alignment.BottomCenter)
                    .fillMaxWidth()
                    .background(Color.Black.copy(alpha = 0.45f))
                    .padding(horizontal = 16.dp, vertical = 8.dp),
                verticalArrangement = Arrangement.Center
            ) {
                if (duration > 0L) {
                    Slider(
                        value = position.coerceIn(0L, duration).toFloat(),
                        onValueChange = {
                            dragging = true
                            position = it.toLong()
                        },
                        onValueChangeFinished = {
                            player.seekTo(position)
                            dragging = false
                        },
                        valueRange = 0f..duration.toFloat(),
                        colors = SliderDefaults.colors(
                            thumbColor = Color.White,
                            activeTrackColor = Color.White,
                            inactiveTrackColor = Color.White.copy(alpha = 0.35f)
                        )
                    )
                }
                Row(Modifier.fillMaxWidth()) {
                    Text(
                        "${fmtMs(position)} / ${fmtMs(duration)}",
                        color = Color.White,
                        modifier = Modifier.weight(1f)
                    )
                    Text("本地视频", color = Color.White.copy(alpha = 0.7f))
                }
            }
        }
    }
}

private fun fmtMs(ms: Long): String {
    val total = (ms / 1000L).coerceAtLeast(0L)
    val minutes = total / 60L
    val seconds = total % 60L
    return "%d:%02d".format(minutes, seconds)
}
