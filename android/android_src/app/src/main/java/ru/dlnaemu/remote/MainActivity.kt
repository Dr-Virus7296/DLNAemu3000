package ru.dlnaemu.remote

import android.graphics.Color
import android.os.Bundle
import android.view.KeyEvent
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.runtime.LaunchedEffect
import ru.dlnaemu.remote.data.Prefs
import ru.dlnaemu.remote.data.SkinStore
import ru.dlnaemu.remote.ui.RemoteApp
import ru.dlnaemu.remote.ui.Skin
import ru.dlnaemu.remote.ui.RemoteTheme

class MainActivity : ComponentActivity() {
    private val vm: RemoteViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
        )
        super.onCreate(savedInstanceState)
        // обложки: сервер на роутере может готовить крупную картинку дольше 10 с (стандартный тайм-аут Coil)
        coil.Coil.setImageLoader(
            coil.ImageLoader.Builder(this)
                .okHttpClient {
                    okhttp3.OkHttpClient.Builder()
                        .connectTimeout(10, java.util.concurrent.TimeUnit.SECONDS)
                        .readTimeout(30, java.util.concurrent.TimeUnit.SECONDS)
                        .build()
                }
                .crossfade(true)
                .build(),
        )
        // скин из кэша телефона — сразу, ещё до связи с сервером (свежесть сверим при подключении)
        if (Prefs(this).skinChoice != SkinStore.BUILTIN) SkinStore.loadCached(this)?.let { Skin.apply(it) }
        setContent {
            // светлый скин — тёмные значки строки состояния и навигации, тёмный — светлые
            val light = Skin.cur.light
            LaunchedEffect(light) {
                val st = if (light) SystemBarStyle.light(Color.TRANSPARENT, Color.TRANSPARENT) else SystemBarStyle.dark(Color.TRANSPARENT)
                enableEdgeToEdge(statusBarStyle = st, navigationBarStyle = st)
            }
            RemoteTheme { RemoteApp(vm) }
        }
    }

    // подключение держим, только пока приложение на экране (экономит батарею; сервер сам закрывает канал)
    override fun onStart() {
        super.onStart()
        vm.connect()
    }

    override fun onStop() {
        vm.disconnect()
        super.onStop()
    }

    // кнопки громкости телефона — громкость ресивера
    override fun onKeyDown(keyCode: Int, event: KeyEvent?): Boolean {
        // на телефоне кнопки громкости работают как обычно (громкость музыки телефона)
        if (vm.volKeys.value && vm.device.value == RemoteViewModel.Device.RX && vm.now.value.online && !vm.now.value.standby) {
            when (keyCode) {
                KeyEvent.KEYCODE_VOLUME_UP -> { vm.volStep(+1); return true }
                KeyEvent.KEYCODE_VOLUME_DOWN -> { vm.volStep(-1); return true }
            }
        }
        return super.onKeyDown(keyCode, event)
    }
}
