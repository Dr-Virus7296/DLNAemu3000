package ru.dlnaemu.remote.data

import android.content.Context
import android.net.ConnectivityManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.net.Inet4Address
import java.util.concurrent.TimeUnit

/** Поиск сервера dlna-emu в локальной сети: опрос /app/v1/info по подсети /24. */
object Discovery {
    data class Found(val url: String, val name: String)

    private fun prefix(ctx: Context): String? {
        val cm = ctx.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val net = cm.activeNetwork ?: return null
        val lp = cm.getLinkProperties(net) ?: return null
        val addr = lp.linkAddresses.map { it.address }
            .firstOrNull { it is Inet4Address && it.isSiteLocalAddress } ?: return null
        val b = addr.address
        return "${b[0].toInt() and 255}.${b[1].toInt() and 255}.${b[2].toInt() and 255}."
    }

    suspend fun scan(ctx: Context, port: Int = 8088): List<Found> = coroutineScope {
        val p = prefix(ctx) ?: return@coroutineScope emptyList<Found>()
        val client = OkHttpClient.Builder()
            .connectTimeout(350, TimeUnit.MILLISECONDS)
            .readTimeout(900, TimeUnit.MILLISECONDS)
            .build()
        (1..254).map { i -> async(Dispatchers.IO) { probe(client, "http://$p$i:$port") } }
            .awaitAll().filterNotNull()
    }

    private fun probe(client: OkHttpClient, base: String): Found? = try {
        client.newCall(Request.Builder().url("$base/app/v1/info").build()).execute().use { r ->
            val j = JSONObject(r.body?.string().orEmpty())
            if (j.optString("app") == "dlna-emu") Found(base, j.optString("name", "DLNA-emu")) else null
        }
    } catch (e: Exception) {
        null
    }
}
