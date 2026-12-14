package com.lingua.app.data.store

import android.content.Context
import java.io.File

/**
 * 应用私有存储分项统计。只读扫描，不改动任何文件。
 *
 * 分区按写入方划分，和「缓存管理」页的逐课离线缓存不是一回事：
 * - 课程包：filesDir/courses/，导入时解压落盘，会被长期保留；
 * - 音频缓存：filesDir/audio/，播放/预取时下载的媒体；
 * - 字幕缓存：filesDir/lrc/，LRC 文本；
 * - 更新包：cacheDir/updates/，下载好的 APK；
 * - 临时残留：courses/tmp-*、courses/sub-*.zip，导入中断后可能留下；
 * - 其他：filesDir 下未归类的文件（数据库、偏好等）。
 */
data class StorageItem(
    val name: String,
    val bytes: Long,
    val fileCount: Int,
    val dir: File,
    val hint: String,
    val deletable: Boolean = true,
)

data class StorageReport(
    val items: List<StorageItem>,
    val totalBytes: Long,
    val appSizeBytes: Long,
)

object StorageScanner {
    private fun File.treeSize(): Pair<Long, Int> {
        if (!exists()) return 0L to 0
        if (isFile) return length() to 1
        var bytes = 0L
        var count = 0
        walkTopDown().forEach { f ->
            if (f.isFile) {
                bytes += f.length()
                count++
            }
        }
        return bytes to count
    }

    fun scan(ctx: Context): StorageReport {
        val app = ctx.applicationContext
        val files = app.filesDir
        val courses = File(files, "courses")
        val audio = File(files, "audio")
        val lrc = File(files, "lrc")
        val updates = File(app.cacheDir, "updates")

        fun size(dir: File, predicate: (File) -> Boolean = { true }): Pair<Long, Int> {
            if (!dir.exists()) return 0L to 0
            var bytes = 0L
            var count = 0
            dir.walkTopDown().forEach { f ->
                if (f.isFile && predicate(f)) {
                    bytes += f.length()
                    count++
                }
            }
            return bytes to count
        }

        // 课程正文：courses 下除 tmp-* / sub-* 之外的全部内容
        val courseAll = size(courses)
        val tmp = size(courses) { f ->
            val relative = f.relativeTo(courses).path
            val top = relative.substringBefore('/')
            top.startsWith("tmp-") || top.startsWith("sub-")
        }
        val courseBytes = courseAll.first - tmp.first
        val courseCount = courseAll.second - tmp.second

        val audioSize = size(audio)
        val lrcSize = size(lrc)
        val updateSize = size(updates)

        // filesDir 下不属于上面任何分区的文件
        val known = setOf("courses", "audio", "lrc")
        val other = size(files) { f ->
            val top = f.relativeTo(files).path.substringBefore('/')
            top !in known
        }

        val items = listOf(
            StorageItem(
                "课程包", courseBytes, courseCount, courses,
                "从 zip / json / 资源站导入的课程内容，含包内音频与字幕；删除课程后释放",
            ),
            StorageItem(
                "音频缓存", audioSize.first, audioSize.second, audio,
                "可重复下载",
            ),
            StorageItem(
                "字幕缓存", lrcSize.first, lrcSize.second, lrc,
                "可重复下载",
            ),
            StorageItem(
                "更新包", updateSize.first, updateSize.second, updates,
                "安装完可删",
            ),
            StorageItem(
                "临时残留", tmp.first, tmp.second, courses,
                "可安全删除",
            ),
            StorageItem(
                "其他数据", other.first, other.second, files,
                "建议保留",
                deletable = false,
            ),
        ).filter { it.bytes > 0 || it.name in setOf("课程包", "音频缓存") }

        val dirBytes = items.sumOf { it.bytes }
        return StorageReport(
            items = items,
            totalBytes = dirBytes,
            appSizeBytes = dirBytes,
        )
    }

    /** 按大小排序列出某个分区下的直接子项（文件或目录），给「看具体什么占了空间」用。 */
    fun children(item: StorageItem): List<StorageItem> {
        val dir = item.dir
        val list = mutableListOf<StorageItem>()
        when (item.name) {
            "课程包" -> dir.listFiles()?.forEach { f ->
                if (f.name.startsWith("tmp-") || f.name.startsWith("sub-")) return@forEach
                val (b, c) = f.treeSize()
                if (b > 0) list += StorageItem(f.name, b, c, f, "课程包目录")
            }
            "临时残留" -> dir.listFiles()?.forEach { f ->
                if (!f.name.startsWith("tmp-") && !f.name.startsWith("sub-")) return@forEach
                val (b, c) = f.treeSize()
                if (b > 0) list += StorageItem(f.name, b, c, f, "导入中断残留")
            }
            else -> dir.listFiles()?.forEach { f ->
                if (f.isDirectory && f.name == "courses") return@forEach
                if (f.isDirectory && f.name in setOf("audio", "lrc")) return@forEach
                val (b, c) = f.treeSize()
                if (b > 0) list += StorageItem(f.name, b, c, f, "文件")
            }
        }
        return list.sortedByDescending { it.bytes }
    }

    /** 删除一个具体条目；返回是否成功。目录递归删除。 */
    fun delete(target: File): Boolean = runCatching {
        if (target.isDirectory) target.deleteRecursively() else target.delete()
    }.getOrDefault(false)
}
