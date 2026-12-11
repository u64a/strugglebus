plugins {
    alias(libs.plugins.kotlin.multiplatform)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.compose.multiplatform)
}

kotlin {
    jvmToolchain(17)

    jvm()
    listOf(iosArm64(), iosSimulatorArm64()).forEach { target ->
        target.binaries.framework {
            baseName = "Shared"
            isStatic = true
        }
    }

    sourceSets {
        commonMain.dependencies {
            implementation(libs.kotlinx.serialization.core)
            implementation(libs.kotlinx.coroutines.core)
            implementation(libs.kotlinx.datetime)
            implementation(libs.kotlinx.io.core)
            implementation(libs.ktor.client.core)
            implementation(libs.compose.runtime)
            implementation(libs.compose.foundation)
            implementation(libs.compose.ui)
            implementation(libs.compose.material3)
        }
        iosMain.dependencies {
            implementation(libs.ktor.client.darwin)
        }
        commonTest.dependencies {
            implementation(kotlin("test"))
            implementation(libs.kotlinx.coroutines.test)
            implementation(libs.ktor.client.mock)
        }
        jvmTest.dependencies {
            // Reference implementation for the differential tests: the same Moshi the Android app uses.
            implementation(libs.moshi.kotlin)
            // And OkHttp's HttpUrl, the reference for how bus URLs are built.
            implementation(libs.okhttp)
        }
    }
}

tasks.withType<Test>().configureEach {
    // The contract fixtures are read from the repository's contracts/ folder, the one copy every side tests.
    systemProperty("strugglebus.contracts", rootProject.projectDir.resolve("../../contracts").canonicalPath)
}

// The Keychain and trust evaluation need a booted simulator's securityd and trustd, which the default
// standalone spawn lacks (errSecNotAvailable). The ipad workflow boots one and names it here.
providers.gradleProperty("strugglebus.iosTestDevice").orNull?.let { testDevice ->
    tasks.withType<org.jetbrains.kotlin.gradle.targets.native.tasks.KotlinNativeSimulatorTest>().configureEach {
        device.set(testDevice)
        standalone.set(false)
    }
}
