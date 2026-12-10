# Cameras on a node's own Wi-Fi hotspot

StreamBridge does not touch the node's network. The usual and recommended
setup is: the cameras join the site's Wi-Fi or LAN, and the node reaches them
there. Make the node a hotspot only when a site has no network the cameras can
join, and do it deliberately, with the settings below.

## Why StreamBridge 1.x hotspots kept cameras out

The 1.x installers made the Pi a hotspot by default, and cameras such as the
TP-Link Tapo (2.4 GHz, WPA2-PSK only) often could not join it:

| Problem | Effect |
| --- | --- |
| No Wi-Fi country set | The Pi uses the restrictive "world" regulatory domain; some channels cannot transmit |
| Cipher left to defaults (1.7 to 1.9) | The hotspot could advertise mixed WPA/WPA2 or TKIP, which many cameras refuse |
| Channels 12 and 13 and 5 GHz offered | Not usable by 2.4 GHz cameras, or not allowed in the world domain |
| `pkill dnsmasq` on every recovery | The hotspot's DHCP server died; a camera renewing its address got none |
| One radio, hotspot only | The Pi left the site Wi-Fi (and with it the VPN), and every camera had to be set up again on the hotspot |
| The same name and password on every unit | Anyone who knew one knew all |

## Settings that work with 2.4 GHz cameras

On Raspberry Pi OS Bookworm (NetworkManager), as root, **only on a node that has
another way to reach the network** (Ethernet, or a second, USB Wi-Fi adapter for
the hotspot). Never on a node whose only link to the fleet is the same Wi-Fi.

```bash
raspi-config nonint do_wifi_country IN        # your country code: this sets the regulatory domain
IFACE=wlan1                                   # the second adapter; wlan0 only if the node is on Ethernet
SSID="cams-$(hostname)"                       # unique per node
PSK="$(openssl rand -base64 18)"              # unique per node; keep it in your password manager
nmcli connection add type wifi ifname "$IFACE" con-name cam-hotspot autoconnect yes ssid "$SSID" \
  802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 6 \
  ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method disabled \
  wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$PSK" \
  wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp wifi-sec.pmf disable
nmcli connection up cam-hotspot
```

| Setting | Why |
| --- | --- |
| Country code | Lets the radio use the channels your country allows, with the right power |
| Band `bg`, channel 1, 6 or 11 | 2.4 GHz, non-overlapping channels every camera supports |
| `proto rsn`, `pairwise ccmp`, `group ccmp` | WPA2 with AES only: what cameras expect; no TKIP |
| `pmf disable` | Some cameras fail to join when management frame protection is required |
| `ipv4.method shared` | NetworkManager runs DHCP for the cameras itself; do not kill its dnsmasq |
| A unique name and password per node | One leaked password opens one site, not all |

If cameras on the hotspot get an address but cannot reach the node, check
that DHCP hands them the node as their gateway. One field unit needed this,
added by hand as `/etc/NetworkManager/dnsmasq-shared.d/streambridge.conf`:

```
dhcp-option=option:router,10.42.0.1
```

NetworkManager reads that folder for every shared (hotspot) connection, so
remove the file when the hotspot goes, or it applies to the next one.

Then add each camera on the hotspot in its own app (a Tapo camera's app needs
internet during setup: the node must have Ethernet for that), and add it in
StreamBridge with its `10.42.0.x` address. Reserve the address in the camera
or check it in `nmcli device wifi show-password` / the DHCP leases
(`/var/lib/NetworkManager/dnsmasq-*.leases`).

To remove it: `nmcli connection delete cam-hotspot`. Nothing else was changed.
