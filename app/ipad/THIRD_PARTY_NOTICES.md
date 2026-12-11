# Third-party notices: `app/ipad`

The `shared` module contains code ported from the projects below. They are redistributed under their own
licences.

## Moshi

- **Where:** `shared/src/commonMain/kotlin/com/strugglebus/shared/json/` (`JsonReader.kt`, and the Moshi
  reading and writing rules followed in `WireJson.kt` and `WireNumbers.kt`).
- **Ported from:** Square's Moshi 1.15.1, <https://github.com/square/moshi>, whose `JsonReader` derives from
  Google's Gson.
- Copyright (C) 2010 Google Inc.
- Copyright (C) 2014 Square, Inc.
- Licensed under the Apache License, Version 2.0.

## OkHttp

- **Where:** `shared/src/commonMain/kotlin/com/strugglebus/shared/network/BusUrl.kt`, which ports `HttpUrl`'s
  query canonicalisation.
- **Ported from:** Square's OkHttp 4.12.0, <https://github.com/square/okhttp>.
- Copyright (C) 2015 Square, Inc.
- Licensed under the Apache License, Version 2.0.

No code is copied from the JDK (OpenJDK). The JVM-only APIs are replaced by Kotlin's standard library,
kotlinx-datetime and Ktor; `java.time`, `java.net.URI` and `java.util.Base64` appear only in the JVM tests, as
references.

## Apache License, Version 2.0

Licensed under the Apache License, Version 2.0 (the "License"); you may not use these files except in compliance
with the License. You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software distributed under the License is distributed
on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the License for
the specific language governing permissions and limitations under the License.

Moshi, OkHttp and kotlinx/Ktor are used as libraries (OkHttp and Moshi in the JVM tests only) under the same
licence.
