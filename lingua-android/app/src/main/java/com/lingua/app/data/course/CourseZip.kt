package com.lingua.app.data.course

import java.io.BufferedInputStream
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.util.zip.ZipInputStream

/**
 * 纯 JVM 的 zip 处理：边收边解压 + 找出包内所有课程包。
 * 不依赖 Android，方便单元测试覆盖「一个 zip 多门课」和 zip-slip。
 */
object CourseZip {

    /** 解压到 target；条目路径越界直接跳过（zip-slip 防护）。 */
    fun extract(input: InputStream, target: File) {
        target.deleteRecursively()
        target.mkdirs()
        val rootPath = target.canonicalPath
        ZipInputStream(BufferedInputStream(input)).use { zis ->
            while (true) {
                val entry = zis.nextEntry ?: break
                // Windows 自带压缩（Compress-Archive）会写 `subtitles\x.lrc` 这种反斜杠路径，
                // Android 上反斜杠不是分隔符，不归一化就会解压出一个怪名字的文件、字幕找不到。
                val out = File(target, entry.name.replace('\\', '/'))
                val canonical = out.canonicalPath
                if (canonical != rootPath && !canonical.startsWith(rootPath + File.separator)) {
                    zis.closeEntry()
                    continue
                }
                if (entry.isDirectory) {
                    out.mkdirs()
                    zis.closeEntry()
                    continue
                }
                out.parentFile?.mkdirs()
                FileOutputStream(out).use { o -> zis.copyTo(o, 32 * 1024) }
                zis.closeEntry()
            }
        }
    }

    /**
     * 找出目录里所有可作为课程包的 json（按 id 去重，course.json 优先）。
     * 一个 zip 里有多门课时会全部返回，而不是只认第一个。
     */
    fun findPackages(dir: File): List<File> {
        val candidates = dir.walkTopDown()
            .filter { it.isFile && it.extension.equals("json", true) }
            .filter { it.name != "index.json" && it.name != "manifest.json" && !it.name.startsWith(".") }
            .filter { it.length() <= 4L * 1024 * 1024 }
            .toList()

        val ordered = candidates.sortedWith(
            compareByDescending<File> { it.name.equals("course.json", true) }
                .thenBy { it.absolutePath.length }
        )
        val result = mutableListOf<File>()
        val ids = mutableSetOf<String>()
        ordered.forEach { f ->
            val text = runCatching { f.readText() }.getOrNull() ?: return@forEach
            if (!text.contains("\"units\"")) return@forEach
            val pkg = runCatching { CourseParser.parse(text) }.getOrNull() ?: return@forEach
            if (pkg.id.isBlank() || pkg.units.isEmpty()) return@forEach
            if (ids.add(pkg.id)) result += f
        }
        return result
    }
}
