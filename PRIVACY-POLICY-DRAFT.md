# KielPlay Privacy Policy

**Draft for review - not yet a published policy.** This draft describes the
current KielPlay desktop application and its configured online services as
implemented in the source reviewed on December 19, 2026. KielTech must verify
the statements, fill in the marked publisher details, and publish this policy
at a stable public HTTPS URL before using it in a Microsoft Store listing.
This draft is not legal advice.

**Effective date:** [SET THE DATE THIS POLICY IS PUBLISHED]

## Publisher and contact

KielPlay is published by Onyekwere Ezekiel, operating as KielTech, in Nigeria.

For privacy questions or requests, contact: kieltech75@gmail.com

## Information handled by KielPlay

KielPlay does not require a KielPlay account. The application code reviewed
does not include an advertising or analytics SDK. KielPlay may handle the
following information to provide its features:

* **Local settings and library data:** appearance preferences, the chosen
  download and media-library folders, playlists, locally indexed media paths
  and file metadata, artwork thumbnails, feed caches, and (when enabled)
  recent playback/download titles, event types, and timestamps. These are
  stored on the device under the user's Windows application-data folders.
  Recent activity is enabled by default, is capped at 200 entries, can be
  disabled in Settings, and can be cleared from Recent Activity. Disabling it
  stops new entries; it does not automatically erase existing entries.
* **Search terms and page tokens:** searches made in KielPlay's online Home
  feed are sent over HTTPS to KielPlay's Cloudflare Worker. For YouTube
  searches, the Worker uses the search term and page token to request results
  from the YouTube Data API. For Pixabay searches, it sends the search term
  and page number to Pixabay. The Worker does not receive local media files.
  The Home feed is currently paused and hidden in the app; this data flow
  applies if that feature is re-enabled.
* **Media URLs:** when a user asks KielPlay to inspect or download a URL,
  yt-dlp or the selected provider makes requests to that URL's service. The
  service may receive the URL, IP address, and ordinary request/device
  information. YouTube playback uses YouTube's embedded player in Microsoft
  Edge WebView2, which connects to YouTube/Google. If a user signs in to
  YouTube in that player, Google handles the sign-in; KielPlay does not
  receive the user's Google password.
* **Optional music artwork lookup:** this setting is off by default. When
  enabled, KielPlay sends a local track's title, artist, and album information
  to Apple's iTunes Search API to find artwork. KielPlay downloads matching
  artwork and caches it locally.
* **Network and abuse-prevention information:** online requests necessarily
  expose an IP address and ordinary connection metadata to the network
  providers involved. KielPlay's Cloudflare Worker uses the connecting IP for
  rate limiting. The application code does not create a KielPlay user profile
  from that IP.

KielPlay scans only the media folders selected or configured by the user. It
reads file metadata and embedded artwork locally for the library and playback
features. The application does not upload those local media files to KielTech.
Downloads are saved to the folder selected by the user.

## Cloudflare service cache and retention

The Cloudflare Worker stores search-result cache entries in its D1 database.
The source currently sets a five-minute cache lifetime for YouTube search
results and a 24-hour cache lifetime for Pixabay search results and
KinoCheck trending pages. Expired entries are removed during cache updates;
these lifetimes are not a promise that every expired database row is deleted
at the exact expiration second. A daily YouTube search quota counter is also
stored as an aggregate service counter, not as a per-user account record.
Cloudflare rate-limit services use the connecting IP to enforce request
limits.

Cloudflare and the third-party services may process connection data, security
events, or request metadata under their own practices. KielTech must confirm
the Cloudflare account's logging, retention, and subprocessors settings before
publishing this policy; those account-level settings cannot be established
from the application source alone.

## Third-party services

Depending on the feature used, KielPlay may connect to Cloudflare, Google and
YouTube, Pixabay, KinoCheck, NASA, Internet Archive, Wikimedia Commons,
PeerTube instances (including peertube.tv), Apple iTunes Search, and GitHub
for yt-dlp's optional YouTube challenge components. The online Home catalog
providers are currently inactive while that feed is paused. These providers
receive the requests needed to deliver a feature when it is used and may
process data under their own privacy policies and terms. YouTube playback and
WebView2 may also store site data or cookies in the WebView2 user-data profile
on the device.

KielPlay does not control the independent privacy practices, retention, or
security of these providers. Users should review the policies of services
they choose to access. Their service use may be subject to additional terms.

## Storage, choices, and deletion

Local settings, playlists, history, library indexes, feed caches, artwork
caches, and downloaded media remain on the device until the user removes them
or removes the relevant application data. Users can turn off new Recent
Activity entries and clear saved Recent Activity in the app. Downloaded files
can be deleted from their chosen folder. WebView2 site data and cookies are
managed by the WebView2 profile and Windows application data.

KielTech does not currently provide a KielPlay account portal or a server-side
account for users to access or delete. For a privacy request concerning
information that a KielPlay-operated service may control, contact the
publisher above and describe the relevant feature and approximate date.
Third-party providers may need to handle requests about data they process
under their own policies.

## Security

KielPlay uses HTTPS for its configured online search endpoints and validates
those endpoint schemes in the application. No method of local storage or
internet transmission is completely secure. Users should protect access to
their Windows account and device.

## Children

KielPlay is intended for a general audience and is not specifically directed
to children. The Microsoft Store age rating and applicable regional
requirements still apply.

## Changes to this policy

KielTech may update this policy when the application, its online services, or
applicable requirements change. The published policy should show its effective
date and identify material changes.
