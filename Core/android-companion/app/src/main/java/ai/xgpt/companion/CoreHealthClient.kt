package ai.xgpt.companion

import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL

object CoreHealthClient {
    fun probe(port: Int): String {
        if (port !in 1..65535) return "پورت محلی معتبر نیست."
        val connection = try {
            URL("http://127.0.0.1:$port/api/v1/health").openConnection() as HttpURLConnection
        } catch (_: Exception) {
            return "اتصال به API محلی برقرار نشد."
        }

        return try {
            connection.instanceFollowRedirects = false
            connection.requestMethod = "GET"
            connection.connectTimeout = 2_000
            connection.readTimeout = 2_000
            connection.setRequestProperty("Accept", "application/json")
            val statusCode = connection.responseCode
            if (statusCode != HttpURLConnection.HTTP_OK) {
                return "API پاسخ داد، اما وضعیت HTTP آن $statusCode است."
            }
            val body = readBounded(connection)
            val payload = JSONObject(body)
            if (payload.optString("status") == "ok") {
                "API محلی سالم است · نسخه ${payload.optString("version", "نامشخص")}"
            } else {
                "API محلی پاسخ داد، اما وضعیت آن سالم نیست."
            }
        } catch (_: Exception) {
            "پاسخ API محلی قابل‌اعتبارسنجی نبود."
        } finally {
            connection.disconnect()
        }
    }

    private fun readBounded(connection: HttpURLConnection): String {
        val builder = StringBuilder()
        BufferedReader(InputStreamReader(connection.inputStream, Charsets.UTF_8)).use { reader ->
            while (builder.length <= 2_048) {
                val line = reader.readLine() ?: break
                builder.append(line)
            }
        }
        if (builder.length > 2_048) throw IllegalStateException("Health response exceeded limit")
        return builder.toString()
    }
}
