package com.hydropulse.healthconnect

import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    private val preferences by lazy {
        getSharedPreferences(PREFERENCES_NAME, MODE_PRIVATE)
    }
    private val api by lazy { HydroPulseApi() }
    private lateinit var apiUrlField: EditText
    private lateinit var usernameField: EditText
    private lateinit var passwordField: EditText
    private lateinit var statusText: TextView
    private lateinit var loginButton: Button
    private lateinit var syncButton: Button
    private var accessToken: String? = null

    private val healthPermissionLauncher = registerForActivityResult(
        PermissionController.createRequestPermissionResultContract(),
    ) { grantedPermissions ->
        if (grantedPermissions.containsAll(HealthConnectSync.readPermissions)) {
            syncHealthConnectRecords()
        } else {
            showStatus("Health Connect read access was not granted.")
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        accessToken = preferences.getString(KEY_ACCESS_TOKEN, null)
        setContentView(createContent())
        usernameField.setText(preferences.getString(KEY_USERNAME, ""))
        apiUrlField.setText(
            preferences.getString(KEY_API_URL, DEFAULT_API_URL) ?: DEFAULT_API_URL,
        )
        updateSignedInStatus()
    }

    private fun createContent(): ScrollView {
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(28), dp(24), dp(28))
        }
        content.addView(
            TextView(this).apply {
                text = "HydroPulse Health Connect"
                textSize = 24f
            },
            matchWidth(),
        )
        content.addView(
            TextView(this).apply {
                text = "Import hydration entries from Health Connect into HydroPulse. For Samsung Health, first enable hydration sharing with Health Connect if your device and app version offer it. This app only requests permission to read hydration data."
                textSize = 16f
                setPadding(0, dp(12), 0, dp(16))
            },
            matchWidth(),
        )
        content.addView(
            TextView(this).apply {
                text = "Samsung Health setup\n1. In Samsung Health settings, connect Health Connect and enable water or hydration sharing if available.\n2. Sign in, then tap Sync hydration from Health Connect and grant read access.\n\nHydroPulse imports all hydration records available in Health Connect, not only Samsung Health records. Samsung Health entries are labeled in your history when the source is identified. Sync is manual and import-only; HydroPulse does not write records back."
                textSize = 14f
                setPadding(0, 0, 0, dp(16))
            },
            matchWidth(),
        )

        apiUrlField = input(
            hint = "HydroPulse server URL",
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI,
        )
        usernameField = input(
            hint = "HydroPulse username",
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_NORMAL,
        )
        passwordField = input(
            hint = "Password",
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD,
        )
        content.addView(apiUrlField, inputParams())
        content.addView(usernameField, inputParams())
        content.addView(passwordField, inputParams())

        loginButton = Button(this).apply {
            text = "Sign in"
            setOnClickListener { signIn() }
        }
        content.addView(loginButton, matchWidth())

        syncButton = Button(this).apply {
            text = "Sync hydration from Health Connect"
            setOnClickListener { requestHealthConnectAccess() }
        }
        content.addView(syncButton, matchWidth())

        val signOutButton = Button(this).apply {
            text = "Sign out"
            setOnClickListener { signOut() }
        }
        content.addView(signOutButton, matchWidth())

        statusText = TextView(this).apply {
            textSize = 16f
            setPadding(0, dp(18), 0, 0)
        }
        content.addView(statusText, matchWidth())

        return ScrollView(this).apply {
            isFillViewport = true
            addView(
                content,
                ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
        }
    }

    private fun signIn() {
        val baseUrl = apiUrlField.text.toString().trim()
        val username = usernameField.text.toString().trim()
        val password = passwordField.text.toString()
        if (username.isBlank() || password.isBlank()) {
            showStatus("Enter your HydroPulse username and password.")
            return
        }
        if (!BuildConfig.DEBUG && !baseUrl.startsWith("https://")) {
            showStatus("Use an HTTPS HydroPulse server URL in release builds.")
            return
        }

        setBusy(true, "Signing in...")
        lifecycleScope.launch {
            try {
                val session = api.login(baseUrl, username, password)
                accessToken = session.accessToken
                preferences.edit()
                    .putString(KEY_API_URL, baseUrl.trimEnd('/'))
                    .putString(KEY_USERNAME, session.username)
                    .putString(KEY_ACCESS_TOKEN, session.accessToken)
                    .apply()
                passwordField.text.clear()
                showStatus("Signed in as ${session.username}.")
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                showStatus(error.message ?: "Sign-in failed.")
            } finally {
                setBusy(false)
            }
        }
    }

    private fun requestHealthConnectAccess() {
        if (accessToken.isNullOrBlank()) {
            showStatus("Sign in to HydroPulse before syncing health data.")
            return
        }
        if (!BuildConfig.DEBUG && !apiUrlField.text.toString().trim().startsWith("https://")) {
            showStatus("Use an HTTPS HydroPulse server URL in release builds.")
            return
        }

        val availability = HealthConnectClient.getSdkStatus(this)
        if (availability != HealthConnectClient.SDK_AVAILABLE) {
            showStatus(
                "Health Connect is unavailable. Install or update Health Connect, then try again.",
            )
            return
        }

        val client = HealthConnectClient.getOrCreate(this)
        lifecycleScope.launch {
            try {
                val grantedPermissions = client.permissionController.getGrantedPermissions()
                if (grantedPermissions.containsAll(HealthConnectSync.readPermissions)) {
                    syncHealthConnectRecords()
                } else {
                    healthPermissionLauncher.launch(HealthConnectSync.readPermissions)
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                showStatus(error.message ?: "Could not check Health Connect permissions.")
            }
        }
    }

    private fun syncHealthConnectRecords() {
        val token = accessToken
        if (token.isNullOrBlank()) {
            showStatus("Sign in to HydroPulse before syncing health data.")
            return
        }
        val username = preferences.getString(KEY_USERNAME, "").orEmpty()
        val baseUrl = apiUrlField.text.toString().trim()
        val client = HealthConnectClient.getOrCreate(this)
        setBusy(true, "Reading hydration records from the last 30 days...")

        lifecycleScope.launch {
            try {
                val records = HealthConnectSync(client).readLastThirtyDays()
                if (records.isEmpty()) {
                    showStatus("No hydration records were found in Health Connect for the last 30 days.")
                    return@launch
                }
                val result = api.importHealthRecords(
                    baseUrl = baseUrl,
                    username = username,
                    accessToken = token,
                    records = records,
                )
                showStatus(
                    "Sync complete. Imported ${result.imported} record(s); skipped ${result.skipped} already-synced record(s).",
                )
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                showStatus(error.message ?: "Health Connect sync failed.")
            } finally {
                setBusy(false)
            }
        }
    }

    private fun signOut() {
        accessToken = null
        preferences.edit().remove(KEY_ACCESS_TOKEN).apply()
        updateSignedInStatus()
    }

    private fun updateSignedInStatus() {
        val username = preferences.getString(KEY_USERNAME, "").orEmpty()
        showStatus(
            if (accessToken.isNullOrBlank()) {
                "Sign in to sync your Health Connect hydration records."
            } else {
                "Signed in as $username."
            },
        )
    }

    private fun setBusy(busy: Boolean, message: String? = null) {
        loginButton.isEnabled = !busy
        syncButton.isEnabled = !busy
        if (message != null) showStatus(message)
    }

    private fun showStatus(message: String) {
        statusText.text = message
    }

    private fun input(hint: String, inputType: Int) = EditText(this).apply {
        this.hint = hint
        this.inputType = inputType
        singleLine = true
    }

    private fun inputParams() = LinearLayout.LayoutParams(
        ViewGroup.LayoutParams.MATCH_PARENT,
        ViewGroup.LayoutParams.WRAP_CONTENT,
    ).apply {
        bottomMargin = dp(8)
    }

    private fun matchWidth() = LinearLayout.LayoutParams(
        ViewGroup.LayoutParams.MATCH_PARENT,
        ViewGroup.LayoutParams.WRAP_CONTENT,
    )

    private fun dp(value: Int): Int =
        (value * resources.displayMetrics.density).toInt()

    companion object {
        private const val PREFERENCES_NAME = "hydropulse_health_connect"
        private const val KEY_API_URL = "api_url"
        private const val KEY_USERNAME = "username"
        private const val KEY_ACCESS_TOKEN = "access_token"
        private const val DEFAULT_API_URL = "http://10.0.2.2:8000"
    }
}
