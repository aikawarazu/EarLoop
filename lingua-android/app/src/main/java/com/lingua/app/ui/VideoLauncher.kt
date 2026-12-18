package com.lingua.app.ui

import android.content.Context
import android.content.Intent
import android.net.Uri
import com.lingua.app.data.course.VideoRef

private const val BILI_PKG = "tv.danmaku.bili"
private const val BILI_INTL_PKG = "com.bilibili.app.in"

/**
 * 外链视频：B 站优先唤起客户端，失败再退回浏览器。
 * 支持 VideoRef.bvid、watch/url 里的 /video/BV...，以及 embed 里的 bvid 参数。
 */
fun openExternalVideo(ctx: Context, url: String, video: VideoRef? = null) {
    val bvid = video?.bvid?.takeIf { it.isNotBlank() } ?: extractBvid(url)
    val page = video?.page?.takeIf { it > 0 }
        ?: runCatching { Uri.parse(url).getQueryParameter("p")?.toIntOrNull() }
            .getOrNull()?.takeIf { it > 0 }
    val isBili = video?.provider?.contains("bili", true) == true ||
        video?.provider?.contains("b站") == true ||
        bvid != null ||
        url.contains("bilibili.com", true) || url.contains("b23.tv", true)

    if (isBili) {
        val deep = if (bvid != null) {
            "bilibili://video/$bvid" + if (page != null) "?page=$page" else ""
        } else {
            null
        }
        val candidates = listOfNotNull(
            deep?.let { Intent(Intent.ACTION_VIEW, Uri.parse(it)) },
            url.takeIf { it.isNotBlank() }?.let { Intent(Intent.ACTION_VIEW, Uri.parse(it)) }
        )
        // 先尝试用官方客户端打开深链/网页，再退回任意能处理 bilibili:// 的 App。
        for (base in candidates) {
            for (pkg in listOf(BILI_PKG, BILI_INTL_PKG)) {
                val intent = Intent(base)
                    .setPackage(pkg)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                if (runCatching { ctx.startActivity(intent) }.isSuccess) return
            }
        }
        deep?.let {
            val intent = Intent(Intent.ACTION_VIEW, Uri.parse(it))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            if (runCatching { ctx.startActivity(intent) }.isSuccess) return
        }
    }

    val fallback = url.ifBlank {
        bvid?.let { "https://www.bilibili.com/video/$it" }.orEmpty()
    }
    if (fallback.isNotBlank()) {
        runCatching {
            ctx.startActivity(
                Intent(Intent.ACTION_VIEW, Uri.parse(fallback))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            )
        }
    }
}

private fun extractBvid(url: String): String? {
    if (url.isBlank()) return null
    val direct = Regex("""(BV[0-9A-Za-z]{10})""").find(url)?.groupValues?.getOrNull(1)
    if (direct != null) return direct
    return runCatching { Uri.parse(url).getQueryParameter("bvid") }.getOrNull()
        ?.takeIf { it.startsWith("BV") }
}
