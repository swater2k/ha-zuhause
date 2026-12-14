<p align="center">
  <img src="custom_components/zuhause/brand/icon@2x.png" alt="Läuft’s? integration icon" width="128">
</p>

<h1 align="center">Läuft’s? for Home Assistant</h1>

<p align="center">
  <a href="https://github.com/hacs/integration"><img src="https://img.shields.io/badge/HACS-Custom-41BDF5.svg" alt="HACS Custom"></a>
  <a href="https://github.com/swater2k/ha-zuhause/releases"><img src="https://img.shields.io/github/v/release/swater2k/ha-zuhause" alt="Release"></a>
</p>

A custom integration for the house API of **Läuft’s?**, a small family app that shows whether movies, music, smart home and internet are working at home. Home Assistant gets the traffic light, the family notice and open problem reports — and can set the notice and resolve reports.

The integration pairs with the house API using a one-time code from the app. No password or long-lived token has to be copied.

> [!NOTE]
> This integration is only useful together with a running Läuft’s? house API.

## Features

- **Traffic light**: overall status and one sensor per category, with the text the family sees in the app
- **Problem**: a binary sensor that turns on as soon as anything is not working, with the affected categories as attribute
- **Notice**: the current notice to the family, whether set by hand, by Home Assistant or automatically by the house API
- **Reports**: number of open problem reports with the reports as attribute, plus events when a report comes in or gets resolved
- **Self-help tips**: how often the tips in the app helped before someone reported a problem
- **Actions**: set and clear the notice, resolve and reopen reports
- **Stable entity IDs**: entities are named after the integration and entity only, never after an area

## Requirements

- Home Assistant **2026.2** or newer
- Läuft’s? house API **0.1.3** or newer
- An admin account in the Läuft’s? app to create the pairing code

## Installation

1. HACS → ⋮ → **Custom repositories** → add `https://github.com/swater2k/ha-zuhause`, type **Integration**
2. Download **Läuft’s?** and restart Home Assistant
3. **Settings → Devices & services → Add integration → Läuft’s?**

Manual alternative: copy `custom_components/zuhause` into your `custom_components` folder and restart.

## Setup

1. In the Läuft’s? app (German only): **Geräte (Admin) → Gerät koppeln**, choose **Home Assistant** at the top and tap **Code erzeugen**. The code is valid for 10 minutes and can be used once.
2. Enter the address of the house API and the code in Home Assistant.

| Field | Default | Description |
|---|---|---|
| House API URL | – | Address of the house API, for example `https://zuhause.example.com` |
| Pairing code | – | Code from the app, with or without the dash |
| Verify SSL certificate | on | Turn off only for self-signed certificates |

Home Assistant then appears in the app's device list as **Integration** and can be signed out there at any time. A code created for a phone is rejected, because a device may not manage notices and reports.

If the session ends — for example because it was signed out in the app — Home Assistant asks to pair again with a new code. **Reconfigure** changes the address, also with a new code. In both cases the old session is signed out.

### What the integration may do

The house API gives Home Assistant its own role. It may read the status, reports and tip counts, set and clear the notice and change the status of reports. It may not pair devices, manage sessions, upload app versions or report problems itself.

### Options

| Option | Default | Description |
|---|---|---|
| Polling interval | `30 s` | How often the house API is queried (15–300 s) |

## Entities

All entities belong to one service device **Läuft’s?**. Category names come from the configuration of the house API.

| Entity | Type | Description |
|---|---|---|
| Status | sensor (enum) | `gruen`, `gelb`, `rot` or `unbekannt`, shown as Working, Partly working, Not working, Unknown |
| *Category name* | sensor (enum) | Status of one category; text as attribute. Categories removed from the house API become unavailable. |
| Problem | binary sensor (problem) | On if the overall status is yellow or red; affected categories as attribute |
| Notice | sensor | Text of the current notice, unknown if there is none |
| Notice active | binary sensor | On while a notice is shown; `text`, `set_by`, `automatic`, `set_at`, `until` as attributes |
| Open reports | sensor | Number of open reports; reports with `report_id`, `category_name`, `reported_by`, `text`, `created` as attribute |
| Tips helped / Tips did not help | sensor | Totals; counts per category as attribute |
| Monitoring | binary sensor (connectivity, diagnostic) | Whether the house API reaches its monitoring |
| House API version | sensor (diagnostic) | Version of the house API |

Diagnostic data from the app is not passed on to Home Assistant.

## Events

| Event | Fired when | Data |
|---|---|---|
| `zuhause_report_created` | a new report comes in | `report_id`, `category`, `category_name`, `reported_by`, `text`, `created` |
| `zuhause_report_resolved` | a report is no longer open | same as above |

Reports that already exist when Home Assistant starts are not fired again.

```yaml
automation:
  - alias: Läuft’s? new report
    triggers:
      - trigger: event
        event_type: zuhause_report_created
    actions:
      - action: notify.mobile_app_phone
        data:
          title: "Problem: {{ trigger.event.data.category_name }}"
          message: "{{ trigger.event.data.reported_by }}: {{ trigger.event.data.text or 'no description' }}"
```

## Actions

| Action | Description |
|---|---|
| `zuhause.set_notice` | Show a notice in the app. `text` (up to 200 characters), optional `hours` (1–168) until it disappears. Takes precedence over the automatic notice. |
| `zuhause.clear_notice` | Remove the current notice, manual or automatic. An automatic notice only comes back after the next all-clear. |
| `zuhause.resolve_report` | Mark a report as resolved, with an optional `note` that is visible in the app |
| `zuhause.reopen_report` | Set a resolved report back to open |

The field `config_entry_id` is only needed if more than one house API is set up.

```yaml
automation:
  - alias: Läuft’s? notice when the internet is down
    triggers:
      - trigger: state
        entity_id: binary_sensor.fritz_box_connection
        to: "off"
        for: "00:02:00"
    actions:
      - action: zuhause.set_notice
        data:
          text: The internet is down. We know and are on it.
          hours: 2
```

## Removal

1. **Settings → Devices & services → Läuft’s? → ⋮ → Delete** — the session is signed out at the house API as well
2. Remove the repository in HACS and restart Home Assistant

## Troubleshooting

- **"The code is wrong or has expired"**: codes are valid for 10 minutes and only once. Create a new one.
- **"This code is for a device"**: choose **Home Assistant** at the top of the pairing dialog in the app.
- **"Too many wrong codes"**: after 10 wrong codes within 10 minutes the house API locks pairing for 10 minutes.
- **"House API not reachable"**: check the address. Home Assistant has to reach it, including internal DNS names.
- **Asked to pair again**: the session was signed out in the app or the house API rejected the stored token. Create a new code.
- **Diagnostics**: Settings → Devices & services → Läuft’s? → ⋮ → Download diagnostics. Address, token, names and texts are left out.

```yaml
logger:
  logs:
    custom_components.zuhause: debug
```

## License

[MIT](LICENSE)
