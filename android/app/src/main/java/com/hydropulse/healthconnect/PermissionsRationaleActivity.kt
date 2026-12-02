package com.hydropulse.healthconnect

import android.app.Activity
import android.os.Bundle
import android.view.Gravity
import android.widget.TextView

class PermissionsRationaleActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(
            TextView(this).apply {
                text = "HydroPulse reads hydration records from Health Connect only after you grant access and tap Sync. The records are sent to the HydroPulse server you configured so they can appear in your account history. HydroPulse does not write records to Health Connect or read other health data types. You can revoke access at any time in Health Connect settings."
                textSize = 16f
                gravity = Gravity.CENTER_VERTICAL
                setPadding(48, 48, 48, 48)
            },
        )
    }
}
