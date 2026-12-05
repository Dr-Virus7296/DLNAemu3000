package ru.dlnaemu.remote.ui

import androidx.compose.ui.graphics.toArgb

import android.annotation.SuppressLint
import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.webkit.JsPromptResult
import android.webkit.JsResult
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.EditText
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import ru.dlnaemu.remote.R

/**
 * Страница веб-панели dlna-emu внутри приложения. Сервер видит маркер DlnaEmuApp в User-Agent и отдаёт её без бокового
 * меню и шапки — как во вкладке «Каталоги» веба; все формы и ссылки работают как в браузере.
 * [editMode] — сразу включить режим правки тегов (для папок локальных файлов).
 * [playlistMode] — сразу запустить создание/правку локального плейлиста (кнопка «Плейлист» веб-каталога).
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun WebScreen(
    base: String, path: String, title: String,
    editMode: Boolean = false, playlistMode: Boolean = false, onClose: () -> Unit,
) {
    var web by remember { mutableStateOf<WebView?>(null) }
    var progress by remember { mutableStateOf(0) }
    var plStarted by remember { mutableStateOf(false) }
    val ctx = LocalContext.current
    // выбор файла для <input type="file"> (обложка трека): WebView сам окно выбора не открывает
    var chooserCb by remember { mutableStateOf<ValueCallback<Array<Uri>>?>(null) }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { res ->
        val cb = chooserCb
        chooserCb = null
        cb?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(res.resultCode, res.data))
    }

    BackHandler(enabled = true) {
        val w = web
        if (w != null && w.canGoBack()) w.goBack() else onClose()
    }

    Column(Modifier.fillMaxSize()) {
        Row(
            Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 20.dp, bottom = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            BackBtn(stringResource(R.string.back)) {
                val w = web
                if (w != null && w.canGoBack()) w.goBack() else onClose()
            }
            Text(
                title, color = Pal.text, fontSize = 22.sp, fontWeight = FontWeight.Bold,
                maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f).padding(start = 14.dp),
            )
        }
        if (progress in 1..99) {
            LinearProgressIndicator(color = Pal.green, trackColor = Pal.stroke, modifier = Modifier.fillMaxWidth().height(2.dp))
        } else {
            Row(Modifier.fillMaxWidth().height(2.dp)) {}
        }
        AndroidView(
            modifier = Modifier.weight(1f).fillMaxWidth(),
            factory = { c ->
                WebView(c).apply {
                    setBackgroundColor(Pal.bg.toArgb())
                    settings.javaScriptEnabled = true
                    settings.domStorageEnabled = true
                    settings.userAgentString = settings.userAgentString + " DlnaEmuApp"
                    webChromeClient = object : WebChromeClient() {
                        override fun onProgressChanged(view: WebView?, newProgress: Int) {
                            progress = newProgress
                        }

                        // JS-диалоги: без своих обработчиков confirm() в WebView молча отвечает «нет», а alert()/prompt()
                        // могут не показываться — кнопки веб-панели («Удалить?», сообщения об ошибках) тогда «ничего не делают»
                        override fun onJsAlert(view: WebView?, url: String?, message: String?, result: JsResult): Boolean =
                            showJsDialog(c, message, result, withCancel = false)

                        override fun onJsConfirm(view: WebView?, url: String?, message: String?, result: JsResult): Boolean =
                            showJsDialog(c, message, result, withCancel = true)

                        override fun onJsPrompt(
                            view: WebView?, url: String?, message: String?, defaultValue: String?, result: JsPromptResult,
                        ): Boolean {
                            return try {
                                val input = EditText(c).apply { setText(defaultValue.orEmpty()); setSingleLine() }
                                AlertDialog.Builder(c)
                                    .setMessage(message)
                                    .setView(input)
                                    .setPositiveButton(android.R.string.ok) { _, _ -> result.confirm(input.text.toString()) }
                                    .setNegativeButton(android.R.string.cancel) { _, _ -> result.cancel() }
                                    .setOnCancelListener { result.cancel() }
                                    .show()
                                true
                            } catch (_: Exception) {
                                result.cancel()
                                true
                            }
                        }

                        override fun onShowFileChooser(
                            webView: WebView?,
                            callback: ValueCallback<Array<Uri>>?,
                            params: FileChooserParams?,
                        ): Boolean {
                            chooserCb?.onReceiveValue(null)      // предыдущий запрос, если он завис, закрываем
                            chooserCb = callback
                            val intent = try {
                                params?.createIntent()
                            } catch (_: Exception) {
                                null
                            } ?: Intent(Intent.ACTION_GET_CONTENT).apply {
                                addCategory(Intent.CATEGORY_OPENABLE)
                                type = "image/*"
                            }
                            return try {
                                picker.launch(intent)
                                true
                            } catch (_: Exception) {
                                chooserCb = null
                                callback?.onReceiveValue(null)
                                false
                            }
                        }
                    }
                    webViewClient = object : WebViewClient() {
                        override fun onPageFinished(view: WebView?, url: String?) {
                            if (playlistMode && !plStarted) {
                                // первая страница каталога: открыть окно «Плейлист» (дальше режим сам переживает переходы по папкам)
                                view?.evaluateJavascript(
                                    "(function(){if(!window.plState)return false;if(!window.plState().on)window.plClick();return true;})()",
                                ) { r -> if (r == "true") plStarted = true }
                            }
                            if (editMode) {
                                view?.evaluateJavascript(
                                    "(function(){try{sessionStorage.setItem('fe-on','1');}catch(e){}" +
                                        "if(window.feSet)window.feSet(true);})()",
                                    null,
                                )
                            }
                        }
                    }
                    setDownloadListener { u, _, _, _, _ ->
                        try {
                            ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(u)))
                        } catch (_: Exception) {
                            // нет приложения, которое умеет открыть файл
                        }
                    }
                    // страницы веб-панели — в том же скине, что и приложение (id скинов веба и приложения совпадают)
                    applyWebSkin(base)
                    loadUrl(base + path)
                    web = this
                }
            },
        )
    }
}

/** Показывает системный диалог для alert()/confirm() страницы; возвращает true — обработано нами. */
private fun showJsDialog(ctx: android.content.Context, message: String?, result: JsResult, withCancel: Boolean): Boolean {
    return try {
        val b = AlertDialog.Builder(ctx)
            .setMessage(message)
            .setPositiveButton(android.R.string.ok) { _, _ -> result.confirm() }
        if (withCancel) {
            b.setNegativeButton(android.R.string.cancel) { _, _ -> result.cancel() }
            b.setOnCancelListener { result.cancel() }
        } else {
            b.setOnCancelListener { result.confirm() }
        }
        b.show()
        true
    } catch (_: Exception) {
        result.cancel()
        true
    }
}


/** Cookie dlna-skin для веб-панели = текущий скин приложения: страницы, открытые внутри приложения, в том же стиле. */
internal fun applyWebSkin(base: String) {
    try {
        val cm = android.webkit.CookieManager.getInstance()
        cm.setAcceptCookie(true)
        val sid = Skin.cur.id.ifBlank { "default" }
        cm.setCookie(base, "dlna-skin=$sid; path=/; max-age=31536000")
        cm.flush()
    } catch (_: Exception) {
    }
}
