# VLC source build

The manual `Build VLC source runtime` workflow checks out VLC revision
`c650ce1a4e352cc04192229a8878b8b6c312527d` (tag `3.0.17.4`) and builds its
Windows x64 release runtime from source in VideoLAN's tagged build image.
Breakpad crash reporting is disabled.
The build sets release compiler/configuration flags without selecting VLC's
release-installer target, then stages the app runtime with `package-win-common`.
NPAPI and ActiveX browser plugins are not part of the KielPlay runtime.
Before the container exits, its generated build trees are made readable to the
host runner so source inputs and generated configuration can be collected.

The workflow artifact retains the staged runtime, VLC source snapshot,
contrib source archives fetched by the build, their SHA-256 manifest, generated
build configuration, compiler/container records, and candidate notice files.
The notice collector scans the contrib archives and loose contrib inputs
fetched in this build. For loose inputs it collects recognized notice filenames
and known license-text markers, and reports files without those markers.
Marker scanning is not proof that an input has no license terms, and the
result is not the final app notice set until the runtime's modules and linked
dependencies have been reconciled.

To run it, push the workflow and build scripts to `main`, then select
**Actions > Build VLC source runtime > Run workflow**. The workflow does not
build the KielPlay MSIX or publish a source offer. Its artifact is temporary;
the final versioned source bundle must be published separately after its
contents and the exact MSIX have been verified.
