package com.strugglebus.app

import android.app.Application
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import com.strugglebus.app.activity.AdminRepository
import com.strugglebus.app.activity.HumansHistoryRepository
import com.strugglebus.app.activity.HumansRepository
import com.strugglebus.app.activity.MobileMonitorRepository
import com.strugglebus.app.core.model.HumanChannel
import com.strugglebus.app.core.model.HumansHistory
import com.strugglebus.app.core.network.MobileApiClient
import com.strugglebus.app.core.network.MobileWriteApiClient
import com.strugglebus.app.core.network.PinnedHttpClientProvider
import com.strugglebus.app.core.security.AndroidCredentialStore
import com.strugglebus.app.core.settings.AndroidDismissedQuestionStore
import com.strugglebus.app.core.settings.AppSettings
import com.strugglebus.app.core.settings.DismissedQuestionStore
import com.strugglebus.app.core.settings.FileHumansCacheStore
import com.strugglebus.app.core.security.AndroidOperatorGrantStore
import com.strugglebus.app.core.security.AndroidProfileStore
import com.strugglebus.app.enrollment.EnrollmentPayloadParser
import java.io.File

class StruggleBusApplication : Application() {
    lateinit var repository: MobileMonitorRepository
        private set
    lateinit var adminRepository: AdminRepository
        private set
    lateinit var humansRepository: HumansRepository
        private set
    lateinit var settings: AppSettings
        private set
    lateinit var dismissedQuestions: DismissedQuestionStore
        private set
    lateinit var humansHistory: HumansHistoryRepository
        private set

    override fun onCreate() {
        super.onCreate()
        settings = AppSettings(this)
        val moshi = Moshi.Builder()
            .add(KotlinJsonAdapterFactory())
            .build()
        val profileStore = AndroidProfileStore(
            context = this,
            credentialStore = AndroidCredentialStore(this),
        )
        dismissedQuestions = AndroidDismissedQuestionStore(this, profileStore::endpoint)
        val operatorGrantStore = AndroidOperatorGrantStore(this)
        val clientProvider = PinnedHttpClientProvider()
        val humansCache = FileHumansCacheStore(File(noBackupFilesDir, HUMANS_CACHE_FILE))
        repository = MobileMonitorRepository(
            payloadParser = EnrollmentPayloadParser(moshi),
            profileStore = profileStore,
            apiClient = MobileApiClient(moshi, clientProvider = clientProvider),
            operatorGrantStore = operatorGrantStore,
            humansCache = humansCache,
        )
        val monitor = repository
        humansHistory = HumansHistoryRepository(
            store = humansCache,
            currentKey = {
                profileStore.endpoint()?.let { HumansHistory.cacheKey(it, profileStore.deviceInstanceId()) }
            },
            retention = { settings.humansRetention.value },
            fetch = { before, limit -> monitor.history(HumanChannel.NAME, null, before, limit) },
        )
        val writeService = MobileWriteApiClient(moshi, clientProvider)
        adminRepository = AdminRepository(
            monitorRepository = repository,
            writeService = writeService,
            grantStore = operatorGrantStore,
        )
        humansRepository = HumansRepository(
            monitorRepository = repository,
            writeService = writeService,
            grantStore = operatorGrantStore,
        )
    }

    private companion object {
        const val HUMANS_CACHE_FILE = "humans-history.json"
    }
}
