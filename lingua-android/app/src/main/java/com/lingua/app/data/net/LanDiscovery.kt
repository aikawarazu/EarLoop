package com.lingua.app.data.net

import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.NetworkInterface
import java.net.SocketTimeoutException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

/** 扫描到的一台局域网站点。host 是服务端广播的固定名字（如 langsync.local）。 */
data class LanServer(
    val name: String,
    val host: String,
    val port: Int,
    val ips: List<String>
) {
    /**
     * 连接候选：IP 在前（扫描拿到的就是当前可达地址，主网卡排第一），
     * 固定名字兜底。手动填写时则直接走固定名字，IP 变了也不用改。
     */
    val candidates: List<String>
        get() = (ips + host).filter { it.isNotBlank() }.distinct()

    /** 展示用：优先显示固定名字，让人看见「IP 变了也不影响」。 */
    val label: String get() = host.ifBlank { ips.firstOrNull().orEmpty() }

    val detail: String
        get() = when {
            host.isNotBlank() && ips.isNotEmpty() -> "$host　·　${ips.first()}"
            else -> candidates.firstOrNull().orEmpty()
        }
}

/**
 * 局域网自动发现：往 255.255.255.255:31367 喊一声，服务端（tools/webserve/serve.py）
 * 听到就回一段 JSON。比让 Android 解析 .local 可靠得多——系统的 getaddrinfo
 * 对 mDNS 的支持各机型不一，走 UDP 广播则没有这个坑。
 */
class LanDiscovery {

    suspend fun scan(timeoutMs: Long = 2200L): List<LanServer> = withContext(Dispatchers.IO) {
        val found = LinkedHashMap<String, LanServer>()
        val targets = broadcastTargets()
        val socket = try {
            DatagramSocket().apply {
                broadcast = true
                soTimeout = 200
            }
        } catch (e: Exception) {
            return@withContext emptyList()
        }

        try {
            val payload = QUERY.toByteArray(Charsets.UTF_8)
            val deadline = System.currentTimeMillis() + timeoutMs
            var nextSendAt = 0L
            while (System.currentTimeMillis() < deadline) {
                val now = System.currentTimeMillis()
                if (now >= nextSendAt) {
                    // UDP 会丢包，隔一段时间补发一轮
                    for (target in targets) {
                        try {
                            socket.send(DatagramPacket(payload, payload.size, target, PORT))
                        } catch (_: Exception) {
                        }
                    }
                    nextSendAt = now + 450L
                }
                val packet = DatagramPacket(ByteArray(4096), 4096)
                try {
                    socket.receive(packet)
                } catch (_: SocketTimeoutException) {
                    continue
                } catch (_: Exception) {
                    break
                }
                val server = parse(packet) ?: continue
                found[server.key()] = server
            }
        } finally {
            try {
                socket.close()
            } catch (_: Exception) {
            }
        }
        found.values.sortedBy { it.name }
    }

    private fun LanServer.key(): String = "$name|$host|$port|${ips.joinToString(",")}"

    private fun parse(packet: DatagramPacket): LanServer? = try {
        val text = String(packet.data, 0, packet.length, Charsets.UTF_8)
        val o = JSONObject(text)
        if (o.optString("kind") != "lingua-lan") {
            null
        } else {
            val ips = o.optJSONArray("ips")?.let { arr ->
                (0 until arr.length()).mapNotNull { i ->
                    arr.optString(i).takeIf { it.isNotBlank() }
                }
            } ?: emptyList()
            val port = o.optInt("port", 0)
            val host = o.optString("host", "")
            if (port <= 0 || (host.isBlank() && ips.isEmpty())) {
                null
            } else {
                LanServer(
                    name = o.optString("name", "局域网资源站"),
                    host = host,
                    port = port,
                    ips = ips
                )
            }
        }
    } catch (_: Exception) {
        null
    }

    /** 每个网卡的定向广播地址 + 全局广播兜底，兼容只有 /32 掩码的机型。 */
    private fun broadcastTargets(): List<InetAddress> {
        val out = LinkedHashMap<String, InetAddress>()
        try {
            for (nif in NetworkInterface.getNetworkInterfaces()) {
                if (!nif.isUp || nif.isLoopback) continue
                for (addr in nif.interfaceAddresses) {
                    val b = addr.broadcast ?: continue
                    out[b.hostAddress ?: continue] = b
                }
            }
        } catch (_: Exception) {
        }
        try {
            val all = InetAddress.getByName("255.255.255.255")
            out[all.hostAddress ?: "255.255.255.255"] = all
        } catch (_: Exception) {
        }
        return out.values.toList()
    }

    companion object {
        const val PORT = 31367
        const val QUERY = "LINGUA_DISCOVER/1"
    }
}
