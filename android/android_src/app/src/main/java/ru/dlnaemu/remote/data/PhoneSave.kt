package ru.dlnaemu.remote.data

import android.content.ContentValues
import android.content.Context
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import okhttp3.ResponseBody
import java.io.File

/** Сохранение скачанного трека на телефон: Android 10+ — в «Музыка/DLNA EMU» через MediaStore (разрешения не нужны). */
object PhoneSave {
    private const val DIR = "DLNA EMU"

    /** Возвращает человекочитаемое место сохранения. При сбое бросает исключение (недописанный файл удаляется). */
    fun save(ctx: Context, name: String, mime: String, body: ResponseBody): String {
        val safe = name.replace(Regex("[\\\\/:*?\"<>|]"), "_").ifBlank { "track" }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val cr = ctx.contentResolver
            val values = ContentValues().apply {
                put(MediaStore.Audio.Media.DISPLAY_NAME, safe)
                put(MediaStore.Audio.Media.MIME_TYPE, mime)
                put(MediaStore.Audio.Media.RELATIVE_PATH, Environment.DIRECTORY_MUSIC + "/" + DIR)
                put(MediaStore.Audio.Media.IS_PENDING, 1)
            }
            val uri = cr.insert(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, values)
                ?: throw IllegalStateException("не удалось создать файл")
            try {
                val out = cr.openOutputStream(uri) ?: throw IllegalStateException("не удалось открыть файл")
                out.use { o -> body.byteStream().use { it.copyTo(o) } }
                val done = ContentValues().apply { put(MediaStore.Audio.Media.IS_PENDING, 0) }
                cr.update(uri, done, null, null)
            } catch (e: Exception) {
                try { cr.delete(uri, null, null) } catch (_: Exception) {}
                throw e
            }
            return Environment.DIRECTORY_MUSIC + "/" + DIR
        }
        // Android 8–9: без разрешения на запись — в папку приложения
        val dir = File(ctx.getExternalFilesDir(Environment.DIRECTORY_MUSIC), DIR)
        dir.mkdirs()
        val f = File(dir, safe)
        try {
            f.outputStream().use { o -> body.byteStream().use { it.copyTo(o) } }
        } catch (e: Exception) {
            f.delete()
            throw e
        }
        return f.parentFile?.absolutePath ?: dir.absolutePath
    }
}
