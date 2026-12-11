plugins {
    alias(libs.plugins.kotlin.multiplatform)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.compose.multiplatform)
}

// The UI tests' fake bus (src/fakeBus): a Ktor mock engine with fixtures, selected at launch by the
// -StruggleBusFakeBus argument that only the UI-test target passes. It is compiled into the iOS app only
// when this property is set, which only the ipad workflow's build-for-testing step does, and never into
// a Release build: without the property, src/iosRealBus's switch has no fake bus to select.
val fakeBus = providers.gradleProperty("strugglebusFakeBus").orNull == "true"
if (fakeBus) {
    val configuration = providers.environmentVariable("CONFIGURATION").orNull.orEmpty()
    if (configuration.contains("Release", ignoreCase = true)) {
        throw GradleException("The fake bus is for UI tests only: unset strugglebusFakeBus for a $configuration build.")
    }
    tasks.configureEach {
        if (name.contains("Release")) {
            doFirst { throw GradleException("The fake bus is for UI tests only: $name cannot run with strugglebusFakeBus.") }
        }
    }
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
        iosMain {
            kotlin.srcDir(if (fakeBus) "src/iosFakeBus/kotlin" else "src/iosRealBus/kotlin")
            if (fakeBus) {
                kotlin.srcDir("src/fakeBus/kotlin")
                dependencies { implementation(libs.ktor.client.mock) }
            }
        }
        // The fake bus is always compiled and tested on the JVM, so the UI tests' fixtures are checked on every run.
        jvmTest {
            kotlin.srcDir("src/fakeBus/kotlin")
        }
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
