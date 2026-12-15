# Cast Group Sync

Adds a **Synced** media player for every Google Cast speaker and stereo pair (e.g. `media_player.kitchen_nest_synced`) that fixes two problems when playing music to groups of Nest speakers:

- **Every speaker in a group reports the group's playback.** With the built-in Google Cast integration, only the speaker leading a group reports `playing`; the others show `idle` or `off`. The Synced player shows the same state, track, artwork, and position on every speaker the music is playing on, and `group_members` lists them all.
- **Speakers can be added to or removed from music that is already playing** without restarting it (Cast "stream expansion", the same as the Google Home app). This works with `media_player.join` / `media_player.unjoin` and the group controls in the media player dialog.

It reuses the connections of the built-in Google Cast integration, so no extra connections are opened in normal use.

Each Synced player is on its own device and has the speaker's own name (e.g. "Kitchen Nest"). Stereo pairs get one player for the pair, since Cast plays them as a single speaker. TVs and other video devices are skipped, as are speaker groups you've made in the Google Home app (e.g. "Home Audio"); use `join` to play to several speakers instead.

Volume and mute stay per speaker. Play, pause, skip, and seek control the whole group from any of its speakers. Turning off a grouped speaker removes it from the group and the others keep playing; turning off the last speaker stops playback.

**Group Audio** (`media_player.group_audio`) shows whatever is playing on more than one speaker, always under that name, and is `off` when nothing is. Setting its volume sets every speaker in the group to exactly that level (it shows their average); mute mutes them all. Joining speakers to it adds them to the group, and `unjoin` breaks the group up, leaving the first speaker playing. Turning it off quits the app on the whole group, the same as the power button on the Cast entity of the speaker leading it. Only one group is expected at a time; if there are more, it shows the one playing on the most speakers.

Every player has a `reach` attribute: the number of speakers it plays on. It's 1 for a speaker, the group's size for Group Audio, and 0 when Group Audio is off. Sorting by it in descending order puts Group Audio ahead of its members, so a card showing only the top entity shows the group when one is playing and a lone speaker otherwise.

The built-in Google Cast entities that these replace (speakers, stereo pairs, speaker groups like "Home Audio", and the "Speaker + N" groups Cast creates while music plays on several speakers) are hidden, so they drop out of auto-generated dashboards and area views but keep working; Group Audio shows whatever plays on a group, and you can still target a speaker group directly, e.g. to start music on "Home Audio". They aren't disabled, because this integration uses their connections. Unhiding one yourself sticks, and they're all unhidden if Cast Group Sync is disabled or removed.

For example, this action adds the deck and hot tub to whatever the kitchen is playing:

```yaml
action: media_player.join
target:
  entity_id: media_player.kitchen_nest_synced
data:
  group_members:
    - media_player.deck_nest_synced
    - media_player.hot_tub_nest_synced
```

And this removes the deck again:

```yaml
action: media_player.unjoin
target:
  entity_id: media_player.deck_nest_synced
```

If the target speaker isn't playing anything, it joins the music playing on one of the `group_members` instead.

Replace the example entity IDs with the ones shown for your speakers in Home Assistant.

## Read group membership in an automation

`cast_group_sync.get_membership` returns the current Cast cache without
contacting speakers or changing playback. Use it in a script or automation
with `response_variable`. Calls with a user context require an administrator
because the response covers the whole Cast installation.

```yaml
- action: cast_group_sync.get_membership
  response_variable: cast
- variables:
    competing_groups: >-
      {{ cast.groups | selectattr('app_running', 'eq', true)
         | selectattr('members', 'mapping')
         | selectattr('members', 'contains', 'media_player.kitchen')
         | map(attribute='endpoint') | unique | list }}
```

Use the built-in Cast entity ID, not the Synced player, in this example.
The result can include more than one group. For example, a speaker playing
an audiobook in a smaller group can have a Synced player that mirrors a
larger music group. `group_members` still shows the session selected for
control. This action preserves the observations before that choice.

- `speakers` maps built-in speaker and stereo pair IDs to `synced_entity_id`
  (or `null`), `available` and `overlap`. Overlap means two or more distinct
  group receivers with running apps list this speaker. `false` does not
  establish that the speaker is free.
- `groups` lists observations from Google Cast (`source: cast`) and groups
  tracked by this integration (`source: cast_group_sync`). Each record has
  `entity_id` (possibly `null`), `dynamic` (best effort), `connected`,
  `app_running`, `player_state` and `media_updated_at` from the group itself.
  `endpoint` is a number local to this response, even for anonymous groups.
  `duplicate` flags multiple reports for one endpoint; compare them rather
  than counting them twice. Never reuse the number in a later response or
  as a service target. A missing entity ID isn't a target.
- `members` maps built-in player IDs to `app_match` and `session_match`.
  These compare receiver IDs with the group's, not the media title. Either
  can be `null` when unavailable. IDs can differ on legitimate followers.
  `unresolved` counts entries that couldn't be mapped uniquely. A missing
  report has `members: null` and `unresolved: null`; an empty cache has `{}`.
- `cast_feed_available` says whether the stock multizone feed could be read.
  `observed_at` is the time of the lookup, **not** the age of the rosters.
  A connected receiver may still have stale data. A roster isn't proof of
  audible playback, and an idle group's roster isn't an active session.

Use the response as evidence, not as a routing decision. Check the relevant
players again before acting. If reports conflict or are incomplete, don't
stop a group, rejoin a speaker or pick a winner based on this response alone.

## Limitations

- Adding speakers only works when the app allows it (YouTube Music does). If an app doesn't, the action fails with an error that says so.
- Group membership is read from internal parts of the built-in Google Cast integration. If a Home Assistant update changes those, a warning is logged and the Synced players behave like the built-in ones until this integration is updated.
- When Cast moves a group to a different leading speaker, the built-in integration can lose track of it. This integration then asks the speakers which group they're in and connects to it itself, so the group may show as separate speakers for up to about 40 seconds.
- If the speaker leading a group is removed, the remaining speakers may show `idle` until the app reports again.

## Install

1. HACS → Custom repositories → add this repository as an **Integration**.
2. Install, restart Home Assistant.
3. Settings → Devices & services → Add integration → **Cast Group Sync**.

The Google Cast integration must already be set up.

## Troubleshooting

To report a problem with group detection or joining, enable debug logging and include the log:

```yaml
logger:
  logs:
    custom_components.cast_group_sync: debug
    pychromecast.controllers.multizone: debug
```
