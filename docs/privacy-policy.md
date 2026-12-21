---
layout: page
title: KielPlay Privacy Policy
permalink: /privacy-policy/
---

**Effective date: December 20, 2026**

This policy describes how the current KielPlay Windows desktop application
handles information. It is based on the application's behavior reviewed on
December 20, 2026.

## Publisher and contact

KielPlay is published by Onyekwere Ezekiel, operating as KielTech, in Nigeria.

For privacy questions or requests, contact: kieltechsupport@gmail.com

## Information handled by KielPlay

KielPlay does not require a KielPlay account. The application code reviewed
does not include an advertising or analytics SDK. KielPlay may handle the
following information to provide its features:

* **Local settings and library data:** appearance preferences, the chosen
  download and media-library folders, playlists, locally indexed media paths
  and file metadata, artwork thumbnails, and (when enabled)
  recent playback/download titles, event types, and timestamps. These are
  stored on the device under the user's Windows application-data folders.
  Recent activity is enabled by default, is capped at 200 entries, can be
  disabled in Settings, and can be cleared from Recent Activity. Disabling it
  stops new entries; it does not automatically erase existing entries.
* **Home discovery:** the Home feed and its search controls are disabled and
  hidden in the current version. KielPlay does not send Home-feed search
  terms or page tokens to its former Cloudflare search service or catalog
  providers in this version. If Home discovery is reintroduced, this policy
  will be updated to describe its data flows before that feature is enabled.
* **Media URLs:** when a user asks KielPlay to inspect or download a supported
  media URL, yt-dlp or the selected provider makes requests to that URL's
  service. YouTube URLs are blocked by the downloader; YouTube playback uses
  YouTube's embedded player in Microsoft Edge WebView2, which connects to
  YouTube/Google. The service may receive the URL, IP address, and ordinary
  request/device information. If a user signs in to YouTube in that player,
  Google handles the sign-in; KielPlay does not receive the user's Google
  password.
* **Optional music artwork lookup:** this setting is off by default. When
  enabled, KielPlay sends a local track's title, artist, and album information
  to Apple's iTunes Search API to find artwork. KielPlay downloads matching
  artwork and caches it locally.
* **Network information:** when KielPlay makes a user-requested connection
  to a media provider or online service, that provider can receive the
  connecting IP address and ordinary connection metadata. KielTech does not
  use those requests to create a KielPlay user profile.

KielPlay scans only the media folders selected or configured by the user. It
reads file metadata and embedded artwork locally for the library and playback
features. The application does not upload those local media files to KielTech.
Downloads are saved to the folder selected by the user.

## Third-party services

Depending on the feature used, KielPlay may connect to Google and YouTube
when a user plays YouTube content, Apple iTunes Search when the optional
music-artwork lookup is enabled, and the media service identified by a URL a
user chooses to inspect or download. YouTube URLs are not supported by the
downloader. The disabled Home catalog does not currently request results from
its former catalog providers. These providers receive the requests needed to
deliver a feature when it is used and may process data under their own privacy
policies and terms. YouTube playback and WebView2 may also store site data or
cookies in the WebView2 user-data profile on the device.

KielPlay does not control the independent privacy practices, retention, or
security of these providers. Users should review the policies of services
they choose to access. Their service use may be subject to additional terms.

## Storage, choices, and deletion

Local settings, playlists, history, library indexes, artwork caches, and
downloaded media remain on the device until the user removes them or removes
the relevant application data. Home-feed cache files from an earlier version,
if present, may also remain in the application data folder. Users can turn
off new Recent Activity entries and clear saved Recent Activity in the app.
Downloaded files can be deleted from their chosen folder. WebView2 site data
and cookies are managed by the WebView2 profile and Windows application data.

KielTech does not currently provide a KielPlay account portal or a server-side
account for users to access or delete. For a privacy request, contact the
publisher above and describe the relevant feature and approximate date.
Third-party providers may need to handle requests about data they process
under their own policies.

## Security

KielPlay's optional music-artwork lookup uses Apple's HTTPS service. Home
discovery endpoints are not used in the current version. When a user submits
a media URL, the destination and connection behavior depend on that URL and
the provider. No method of local storage or internet transmission is
completely secure. Users should protect access to their Windows account and
device.

## Children

KielPlay is intended for a general audience and is not specifically directed
to children. The Microsoft Store age rating and applicable regional
requirements still apply.

## Changes to this policy

KielTech may update this policy when the application, its online services, or
applicable requirements change. Material changes will be reflected in an
updated policy and effective date.
