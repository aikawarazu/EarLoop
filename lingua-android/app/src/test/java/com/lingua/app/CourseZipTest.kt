package com.lingua.app

import com.lingua.app.data.course.CourseZip
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.file.Files
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

class CourseZipTest {

    private fun pkg(id: String, units: Int, subtitle: Boolean = true): String {
        val audio = if (subtitle) """{"url":"media/a.mp3","lrc":"subtitles/a.lrc"}""" else """{"url":"https://x/a.mp3"}"""
        val list = (1..units).joinToString(",") {
            """{"id":"u$it","index":$it,"title":"Lesson $it","audio":[$audio]}"""
        }
        return """{"schemaVersion":1,"id":"$id","title":"课程 $id","units":[$list]}"""
    }

    private fun zipOf(entries: Map<String, String>): ByteArray {
        val bos = ByteArrayOutputStream()
        ZipOutputStream(bos).use { zos ->
            entries.forEach { (name, body) ->
                zos.putNextEntry(ZipEntry(name))
                zos.write(body.toByteArray(Charsets.UTF_8))
                zos.closeEntry()
            }
        }
        return bos.toByteArray()
    }

    private fun tempDir(): File = Files.createTempDirectory("lingua-zip").toFile()

    @Test
    fun findsEveryPackageInOneZip() {
        val dir = tempDir()
        try {
            val bytes = zipOf(
                mapOf(
                    "a/course.json" to pkg("alpha", 2),
                    "b/course.json" to pkg("beta", 1),
                    "b/content/u1.json" to """{"text":"not a package"}""",
                    "index.json" to """{"courses":[]}"""
                )
            )
            CourseZip.extract(bytes.inputStream(), dir)
            val found = CourseZip.findPackages(dir)
            assertEquals(2, found.size)
            assertTrue(found.any { it.path.replace('\\', '/').endsWith("a/course.json") })
            assertTrue(found.any { it.path.replace('\\', '/').endsWith("b/course.json") })
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun duplicateIdKeepsFirstOnly() {
        val dir = tempDir()
        try {
            val bytes = zipOf(
                mapOf(
                    "course.json" to pkg("same", 3),
                    "old/same.json" to pkg("same", 1)
                )
            )
            CourseZip.extract(bytes.inputStream(), dir)
            val found = CourseZip.findPackages(dir)
            assertEquals(1, found.size)
            assertEquals("course.json", found.first().name)
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun zipSlipEntryNeverEscapesTarget() {
        val parent = tempDir()
        val target = File(parent, "out")
        try {
            val bytes = zipOf(mapOf("../escaped.txt" to "boom", "ok.txt" to "fine"))
            CourseZip.extract(bytes.inputStream(), target)
            assertFalse(File(parent, "escaped.txt").exists())
            assertTrue(File(target, "ok.txt").exists())
        } finally {
            parent.deleteRecursively()
        }
    }

    @Test
    fun rejectsJsonWithoutUnits() {
        val dir = tempDir()
        try {
            val bytes = zipOf(mapOf("course.json" to """{"id":"x","title":"空"}"""))
            CourseZip.extract(bytes.inputStream(), dir)
            assertTrue(CourseZip.findPackages(dir).isEmpty())
        } finally {
            dir.deleteRecursively()
        }
    }
}
