package ru.dlnaemu.remote.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import ru.dlnaemu.remote.R
import ru.dlnaemu.remote.RemoteViewModel
import ru.dlnaemu.remote.RemoteViewModel.Conn
import ru.dlnaemu.remote.data.SkinStore

@Composable
private fun fieldColors() = OutlinedTextFieldDefaults.colors(
    focusedContainerColor = Pal.card, unfocusedContainerColor = Pal.card,
    focusedBorderColor = Pal.green, unfocusedBorderColor = Pal.stroke,
    cursorColor = Pal.green, focusedTextColor = Pal.text, unfocusedTextColor = Pal.text,
    focusedLabelColor = Pal.green, unfocusedLabelColor = Pal.dim,
)

@Composable
private fun Btn(text: String, filled: Boolean, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val shape = skinShape(14)
    Box(
        modifier.height(48.dp).clip(shape)
            .then(if (filled) Modifier.skinPrimary() else Modifier.background(Pal.card).skinBorder(1.dp, Pal.stroke, shape))
            .clickable(onClick = onClick),
        contentAlignment = Alignment.Center,
    ) { Text(text, color = if (filled) Pal.onGreen else Pal.text, fontWeight = FontWeight.SemiBold, fontSize = 15.sp) }
}

@Composable
fun SettingsScreen(vm: RemoteViewModel) {
    val ctx = LocalContext.current
    val url by vm.serverUrl.collectAsStateWithLifecycle()
    val token by vm.token.collectAsStateWithLifecycle()
    val conn by vm.conn.collectAsStateWithLifecycle()
    val name by vm.serverName.collectAsStateWithLifecycle()
    val now by vm.now.collectAsStateWithLifecycle()
    val found by vm.found.collectAsStateWithLifecycle()
    val scanning by vm.scanning.collectAsStateWithLifecycle()
    val volKeys by vm.volKeys.collectAsStateWithLifecycle()
    val keepOn by vm.keepOn.collectAsStateWithLifecycle()

    var addr by remember(url) { mutableStateOf(url) }
    var tok by remember(token) { mutableStateOf(token) }
    var scanned by remember { mutableStateOf(false) }
    LaunchedEffect(scanning) { if (scanning) scanned = true }

    Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp)) {
        ScreenHeader(stringResource(R.string.settings_title))

        val status = when (conn) {
            Conn.ONLINE -> stringResource(R.string.status_online, name.ifBlank { addr })
            Conn.CONNECTING -> stringResource(R.string.connecting)
            Conn.OFFLINE -> stringResource(R.string.status_offline)
            Conn.NONE -> stringResource(R.string.not_configured)
        }
        Text(status, color = if (conn == Conn.ONLINE) Pal.green else Pal.dim, fontSize = 14.sp, fontWeight = FontWeight.Medium)
        if (conn == Conn.ONLINE && now.online) {
            Text(stringResource(R.string.receiver_info, now.model.ifBlank { "—" }, now.host), color = Pal.dim, fontSize = 13.sp)
        }
        Spacer(Modifier.height(16.dp))

        OutlinedTextField(
            value = addr, onValueChange = { addr = it }, singleLine = true,
            label = { Text(stringResource(R.string.server_address)) },
            placeholder = { Text("192.168.1.10:8088", color = Pal.dim) },
            shape = skinShape(16), colors = fieldColors(), modifier = Modifier.fillMaxWidth(),
        )
        Spacer(Modifier.height(10.dp))
        OutlinedTextField(
            value = tok, onValueChange = { tok = it }, singleLine = true,
            label = { Text(stringResource(R.string.access_token)) },
            visualTransformation = PasswordVisualTransformation(),
            shape = skinShape(16), colors = fieldColors(), modifier = Modifier.fillMaxWidth(),
        )
        Spacer(Modifier.height(12.dp))
        Row(Modifier.fillMaxWidth()) {
            Btn(stringResource(R.string.connect), true, Modifier.weight(1f)) { vm.saveServer(addr, tok) }
            Spacer(Modifier.size(10.dp))
            Btn(stringResource(if (scanning) R.string.scanning else R.string.find_server), false, Modifier.weight(1f)) { vm.scan(ctx) }
        }

        if (scanning) {
            Box(Modifier.fillMaxWidth().padding(16.dp), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(24.dp))
            }
        } else if (scanned && found.isEmpty()) {
            Text(stringResource(R.string.nothing_scanned), color = Pal.dim, fontSize = 14.sp, modifier = Modifier.padding(top = 12.dp))
        }
        found.forEach { f ->
            Row(
                Modifier.fillMaxWidth().padding(top = 8.dp).clip(skinShape(14)).background(Pal.card)
                    .clickable { addr = f.url; vm.saveServer(f.url, tok) }.padding(14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(Modifier.weight(1f)) {
                    Text(f.name, color = Pal.text, fontWeight = FontWeight.Medium, fontSize = 15.sp)
                    Text(f.url, color = Pal.dim, fontSize = 12.sp)
                }
            }
        }

        SectionLabel(stringResource(R.string.device_title), Modifier.padding(start = 0.dp, end = 0.dp, top = 22.dp))
        DeviceSwitch(vm)

        SectionLabel(stringResource(R.string.behaviour), Modifier.padding(start = 0.dp, end = 0.dp, top = 22.dp))
        SwitchRow(stringResource(R.string.vol_keys), stringResource(R.string.vol_keys_sub), volKeys) { vm.setVolKeys(it) }
        SwitchRow(stringResource(R.string.keep_on), null, keepOn) { vm.setKeepOn(it) }

        // ---- оформление: скины приходят с сервера (mobile_skins/), выбранный кэшируется в телефоне ----
        SectionLabel(stringResource(R.string.skin_section), Modifier.padding(start = 0.dp, end = 0.dp, top = 22.dp))
        val skins by vm.skinList.collectAsStateWithLifecycle()
        val choice by vm.skinChoice.collectAsStateWithLifecycle()
        val busy by vm.skinBusy.collectAsStateWithLifecycle()
        LaunchedEffect(conn) { if (conn == Conn.ONLINE) vm.loadSkins() }
        val activeName = skins?.let { r -> r.skins.firstOrNull { it.id == r.active }?.name }.orEmpty()
        SkinRow(
            stringResource(R.string.skin_server_default) + (if (activeName.isNotBlank()) " · $activeName" else ""),
            stringResource(R.string.skin_server_default_sub), "", choice == "",
        ) { vm.setSkinChoice("") }
        skins?.skins?.forEach { k ->
            SkinRow(k.name, k.description, k.preview, choice == k.id) { vm.setSkinChoice(k.id) }
        }
        SkinRow(stringResource(R.string.skin_builtin), stringResource(R.string.skin_builtin_sub), "", choice == SkinStore.BUILTIN) {
            vm.setSkinChoice(SkinStore.BUILTIN)
        }
        if (skins == null && conn == Conn.ONLINE) {
            Text(stringResource(R.string.skin_no_server), color = Pal.dim, fontSize = 12.sp, modifier = Modifier.padding(top = 6.dp))
        }
        val r = skins
        if (r != null && choice.isNotBlank() && choice != SkinStore.BUILTIN && choice != r.active && r.skins.any { it.id == choice }) {
            Spacer(Modifier.height(10.dp))
            Btn(stringResource(R.string.skin_make_default), false, Modifier.fillMaxWidth()) { vm.makeSkinDefault(choice) }
        }
        Row(Modifier.fillMaxWidth().padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(
                stringResource(R.string.skin_current, Skin.cur.name), color = Pal.dim, fontSize = 12.sp,
                modifier = Modifier.weight(1f),
            )
            if (busy) CircularProgressIndicator(color = Pal.green, strokeWidth = 2.dp, modifier = Modifier.size(16.dp))
        }
        Spacer(Modifier.height(28.dp))
    }
}

@Composable
private fun SkinRow(title: String, sub: String, preview: String, selected: Boolean, onClick: () -> Unit) {
    val shape = skinShape(14)
    Row(
        Modifier.fillMaxWidth().padding(top = 8.dp).clip(shape)
            .background(if (selected) Pal.greenDark else Pal.card)
            .skinBorder(1.dp, if (selected) Pal.green else Pal.stroke, shape)
            .clickable(onClick = onClick).padding(horizontal = 14.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        val sw = SkinTheme.parseColor(preview)
        Box(
            Modifier.size(18.dp).clip(skinCircle)
                .background(if (selected) Pal.green else (sw ?: Pal.card2))
                .skinBorder(1.dp, Pal.stroke, skinCircle),
        )
        Column(Modifier.weight(1f).padding(start = 12.dp)) {
            Text(title, color = if (selected) Pal.green else Pal.text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
            if (sub.isNotBlank()) Text(sub, color = Pal.dim, fontSize = 12.sp)
        }
    }
}

@Composable
private fun SwitchRow(title: String, sub: String?, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f).padding(end = 12.dp)) {
            Text(title, color = Pal.text, fontSize = 15.sp, fontWeight = FontWeight.Medium)
            if (sub != null) Text(sub, color = Pal.dim, fontSize = 12.sp)
        }
        Switch(
            checked = checked, onCheckedChange = onChange,
            colors = SwitchDefaults.colors(
                checkedThumbColor = Pal.onGreen, checkedTrackColor = Pal.green,
                uncheckedThumbColor = Pal.dim, uncheckedTrackColor = Pal.card2, uncheckedBorderColor = Pal.stroke,
            ),
        )
    }
}
