plugins {
    alias(libs.plugins.kotlin.multiplatform)
    alias(libs.plugins.kotlin.serialization)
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
