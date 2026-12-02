package com.hydropulse.healthconnect

import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.HydrationRecord
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import java.security.MessageDigest
import java.time.Instant
import java.time.temporal.ChronoUnit
import kotlin.math.roundToInt

data class HydrationImportRecord(
    val intakeMl: Int,
    val timestamp: String,
    val clientEntryId: String,
    val notes: String? = null,
)

data class HealthConnectImportResult(
    val imported: Int,
    val skipped: Int,
)

class HealthConnectSync(
    private val healthConnectClient: HealthConnectClient,
) {
    suspend fun readLastThirtyDays(): List<HydrationImportRecord> {
        val endTime = Instant.now()
        val startTime = endTime.minus(30, ChronoUnit.DAYS)
        val entries = mutableListOf<HydrationImportRecord>()
        var pageToken: String? = null

        do {
            val response = healthConnectClient.readRecords(
                ReadRecordsRequest(
                    recordType = HydrationRecord::class,
                    timeRangeFilter = TimeRangeFilter.between(startTime, endTime),
                    ascendingOrder = true,
                    pageSize = 1000,
                    pageToken = pageToken,
                ),
            )
            response.records.forEach { record ->
                val intakeMl = record.volume.inMilliliters.roundToInt()
                if (intakeMl > 0) {
                    val sourcePackage = record.metadata.dataOrigin.packageName
                    entries += HydrationImportRecord(
                        intakeMl = intakeMl,
                        timestamp = record.endTime.toString(),
                        clientEntryId = stableEntryId(
                            sourcePackage,
                            record.metadata.id,
                        ),
                        notes = if (sourcePackage == SAMSUNG_HEALTH_PACKAGE) {
                            "Imported from Samsung Health via Health Connect"
                        } else {
                            null
                        },
                    )
                }
            }
            pageToken = response.pageToken
        } while (pageToken != null)

        return entries
    }

    private fun stableEntryId(dataOrigin: String, recordId: String): String {
        val source = "$dataOrigin:$recordId".toByteArray(Charsets.UTF_8)
        val digest = MessageDigest.getInstance("SHA-256").digest(source)
        val hexDigest = digest.joinToString("") { byte ->
            (byte.toInt() and 0xff).toString(16).padStart(2, '0')
        }
        return "hc:$hexDigest"
    }

    companion object {
        private const val SAMSUNG_HEALTH_PACKAGE = "com.sec.android.app.shealth"

        val readPermissions: Set<String> = setOf(
            HealthPermission.getReadPermission(HydrationRecord::class),
        )
    }
}
