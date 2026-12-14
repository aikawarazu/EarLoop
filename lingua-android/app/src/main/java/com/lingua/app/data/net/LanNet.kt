package com.lingua.app.data.net

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import java.net.Inet4Address

/**
 * 局域网可达性判断。
 *
 * 资源站只可能在同一个 WiFi 里，移动数据下发请求只会白等 8 秒超时。
 * 这里只读 ConnectivityManager 的默认网络，不读 SSID、不申请定位权限，
 * ACCESS_NETWORK_STATE 原本就有。判断失手时最多是「多试一次」，不会影响功能。
 */
object LanNet {

    /**
     * 默认网络是不是能通局域网的链路（WiFi / 以太网；热点也算 WiFi）。
     * VPN 的 activeNetwork 只暴露 VPN transport，底层可能就是家里的 WiFi，
     * 这里放行；真不通时最多多等一次超时，避免开着 VPN 就收不到更新。
     */
    fun isOnWifi(ctx: Context): Boolean {
        val cm = connectivity(ctx) ?: return true // 取不到就不拦，避免误伤
        val caps = cm.getNetworkCapabilities(cm.activeNetwork ?: return false) ?: return false
        return caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) ||
            caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) ||
            caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
    }

    /** 不能连接时返回给用户看的原因；可以试就返回 null。 */
    fun blockReason(ctx: Context): String? =
        if (isOnWifi(ctx)) null else "当前不在 WiFi，资源站只在局域网可达，已跳过连接"

    fun statusText(ctx: Context): String =
        if (isOnWifi(ctx)) "已连 WiFi/VPN，资源站可达" else "当前不是 WiFi，不会连接资源站"

    /**
     * 粗略判断资源站地址是否和本机在同一网段（/24）。
     * 用于「自动补传崩溃日志」这种用户没在场的场景：明显是别的 WiFi 就不打扰。
     * 域名、IPv6、取不到本机 IP 时返回 true（不知道就不拦）。
     */
    fun isLikelySameLan(ctx: Context, rawHost: String): Boolean {
        val target = ipv4Prefix(hostOnly(rawHost)) ?: return true
        val locals = localPrefixes(ctx)
        return locals.isEmpty() || target in locals
    }

    /** 去掉协议、端口、路径，只留主机名，方便和本机网段比对。 */
    fun hostOnly(rawHost: String): String = rawHost.trim()
        .removePrefix("http://")
        .removePrefix("https://")
        .substringBefore('/')
        .substringBefore(':')

    private fun ipv4Prefix(ip: String): String? {
        val parts = ip.split('.')
        if (parts.size != 4) return null
        if (parts.any { p -> p.toIntOrNull()?.let { it in 0..255 } != true }) return null
        return parts.take(3).joinToString(".")
    }

    private fun localPrefixes(ctx: Context): Set<String> {
        val cm = connectivity(ctx) ?: return emptySet()
        val network = cm.activeNetwork ?: return emptySet()
        val props = cm.getLinkProperties(network) ?: return emptySet()
        return props.linkAddresses.mapNotNull { link ->
            val addr = link.address
            if (addr is Inet4Address) ipv4Prefix(addr.hostAddress ?: "") else null
        }.toSet()
    }

    private fun connectivity(ctx: Context): ConnectivityManager? =
        ctx.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
}
