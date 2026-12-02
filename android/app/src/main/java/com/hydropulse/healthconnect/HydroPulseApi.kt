package com.hydropulse.healthconnect

import android.net.Uri
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.time.ZoneId

data class HydroPulseSession(
    val username: String,
    val accessToken: String,
)

class HydroPulseApi {
    suspend fun login(
        baseUrl: String,
        username: String,
        password: String,
    ): HydroPulseSession = withContext(Dispatchers.IO) {
        val response = post(
            url = "${normalizeBaseUrl(baseUrl)}/auth/login",
            body = JSONObject()
                .put("username", username)
                .put("password", password)
                .put("timezone", ZoneId.systemDefault().id),
        )
        HydroPulseSession(
            username = response.getString("username"),
            accessToken = response.getString("access_token"),
        )
    }

    suspend fun importHealthRecords(
        baseUrl: String,
        username: String,
        accessToken: String,
        records: List<HydrationImportRecord>,
    ): HealthConnectImportResult = withContext(Dispatchers.IO) {
        var imported = 0
        var skipped = 0
        val userPath = Uri.encode(username)

        records.chunked(100).forEach { batch ->
            val entries = JSONArray()
            batch.forEach { record ->
                val entry = JSONObject()
                    .put("intake_ml", record.intakeMl)
                    .put("timestamp", record.timestamp)
                    .put("beverage_type", "Water")
                    .put("client_entry_id", record.clientEntryId)
                record.notes?.let { entry.put("notes", it) }
                entries.put(entry)
            }
            val response = post(
                url = "${normalizeBaseUrl(baseUrl)}/integrations/$userPath/import",
                body = JSONObject()
                    .put("provider", "android_health_connect")
                    .put("entries", entries),
                accessToken = accessToken,
            )
            imported += response.getInt("imported")
            skipped += response.getInt("skipped")
        }
        HealthConnectImportResult(imported = imported, skipped = skipped)
    }

    private fun post(
        url: String,
        body: JSONObject,
        accessToken: String? = null,
    ): JSONObject {
        val connection = URL(url).openConnection() as HttpURLConnection
        try {
            connection.requestMethod = "POST"
            connection.connectTimeout = 15_000
            connection.readTimeout = 30_000
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/json")
            if (accessToken != null) {
                connection.setRequestProperty("Authorization", "Bearer $accessToken")
            }
            connection.outputStream.bufferedWriter(Charsets.UTF_8).use { writer ->
                writer.write(body.toString())
            }

            val statusCode = connection.responseCode
            val responseStream = if (statusCode in 200..299) {
                connection.inputStream
            } else {
                connection.errorStream
            }
            val responseText = responseStream?.bufferedReader(Charsets.UTF_8)?.use {
                it.readText()
            }.orEmpty()
            if (statusCode !in 200..299) {
                val detail = runCatching {
                    JSONObject(responseText).optString("detail")
                }.getOrDefault("")
                throw IOException(
                    detail.ifBlank { "HydroPulse request failed with HTTP $statusCode." },
                )
            }
            return JSONObject(responseText)
        } finally {
            connection.disconnect()
        }
    }

    private fun normalizeBaseUrl(baseUrl: String): String =
        baseUrl.trim().trimEnd('/').also {
            require(it.startsWith("https://") || it.startsWith("http://")) {
                "Enter a valid HydroPulse server URL beginning with http:// or https://."
            }
        }
}
