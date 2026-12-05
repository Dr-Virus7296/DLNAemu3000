package ru.dlnaemu.remote.data

import android.content.Context
import org.json.JSONArray

class Prefs(ctx: Context) {
    private val sp = ctx.getSharedPreferences("remote", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = sp.getString("server", "") ?: ""
        set(v) = sp.edit().putString("server", v).apply()

    var token: String
        get() = sp.getString("token", "") ?: ""
        set(v) = sp.edit().putString("token", v).apply()

    var volKeys: Boolean
        get() = sp.getBoolean("volKeys", true)
        set(v) = sp.edit().putBoolean("volKeys", v).apply()

    /** Скин: "" — как на сервере (по умолчанию для всех), "-" — встроенный, иначе id скина сервера. */
    var skinChoice: String
        get() = sp.getString("skinChoice", "") ?: ""
        set(v) = sp.edit().putString("skinChoice", v).apply()

    /** Где играть: "rx" — ресивер, "phone" — этот телефон. */
    var device: String
        get() = sp.getString("device", "rx") ?: "rx"
        set(v) = sp.edit().putString("device", v).apply()

    /** Вкладка какого ресивера выбрана (марка: onkyo / yamaha / pioneer / denon); "" — ресивер по умолчанию. */
    var rxBrand: String
        get() = sp.getString("rxBrand", "") ?: ""
        set(v) = sp.edit().putString("rxBrand", v).apply()

    var keepOn: Boolean
        get() = sp.getBoolean("keepOn", false)
        set(v) = sp.edit().putBoolean("keepOn", v).apply()

    /** Закреплённые подборки (порядок важен). null — пользователь ещё ничего не закреплял. */
    var pins: List<String>?
        get() {
            val s = sp.getString("pins", null) ?: return null
            return try {
                val a = JSONArray(s)
                (0 until a.length()).map { a.getString(it) }
            } catch (e: Exception) {
                null
            }
        }
        set(v) {
            if (v == null) sp.edit().remove("pins").apply()
            else sp.edit().putString("pins", JSONArray(v).toString()).apply()
        }
}
