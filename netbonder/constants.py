"""Application constants, Modern XP color palette, bonding modes, and QoS patterns."""

DEFAULT_PROXY_HOST = "127.0.0.1"
DEFAULT_PROXY_PORT = 18888

# Modern XP Palette (silver-blue workstation theme)
C_BG = "#D4D9E2"
C_PANEL = "#EEF1F7"
C_CARD = "#F6F8FC"
C_BORDER_DARK = "#8E99AD"
C_BORDER_LIGHT = "#FFFFFF"
C_HDR_LEFT = "#0B297A"
C_HDR_RIGHT = "#1E52C8"
C_BTN_BG = "#E4E8F0"
C_BTN_ACTIVE = "#D0D8E8"
C_TEXT = "#182030"
C_MUTED = "#5A657A"
C_BLUE_ACCENT = "#163EB5"
C_GRAPH_LINE = "#15389E"
C_GRAPH_FILL = "#D6E2F7"
C_GRAPH_GRID = "#DCE2EE"
C_BAR_BLUE = "#173FB5"
C_BAR_GREEN = "#82D48E"
C_ROW_ALT = "#EEF2F8"

# Bonding Modes
MODE_SPEED_PLUS = "speed_plus"
MODE_SPEED = "speed"
MODE_REDUNDANT = "redundant"
MODE_LOCAL_LB = "local_lb"

MODE_INFO = {
    MODE_SPEED_PLUS: {
        "short": "Speed+ Hybrid",
        "title": "Speed+ (Chytrý Hybrid)",
        "badge": "SPEED+ HYBRID",
        "desc": (
            "Doporučeno pro běžné používání: chrání hovory, hry a živé streamy (nízká odezva + "
            "záloha při výpadku), zatímco stahování na pozadí (Steam, prohlížeč) spojuje rychlost všech sítí."
        ),
    },
    MODE_SPEED: {
        "short": "Speed Mode",
        "title": "Speed Mode (Maximální rychlost)",
        "badge": "SPEED MODE",
        "desc": (
            "Maximální propustnost: rozkládá paralelní stahování i upload mezi všechny vybrané "
            "linky podle jejich kapacity a při výpadku jedné sítě přepne provoz na ostatní."
        ),
    },
    MODE_REDUNDANT: {
        "short": "Redundant",
        "title": "Redundant Mode (Maximální stabilita)",
        "badge": "REDUNDANT",
        "desc": (
            "Pro kritické hovory a vysílání: nová spojení otevírá souběžně přes až 3 sítě najednou "
            "a vybere nejrychlejší odezvu. Minimální lagy, rychlost omezena nejrychlejší jednotlivou linkou."
        ),
    },
    MODE_LOCAL_LB: {
        "short": "Local LB",
        "title": "Local Load Balancer (Čistý rozkladač)",
        "badge": "LOCAL LB",
        "desc": (
            "Nejjednodušší lokální rozložení: střídá nová spojení rovnoměrně mezi aktivní adaptéry "
            "metodou Least-Connections / Round-Robin bez jakékoliv QoS nebo redundantní režie."
        ),
    },
}

# Hosts and ports detected as latency-sensitive real-time streams or games
STREAMING_AND_GAME_PATTERNS = (
    "twitch.tv",
    "ttvnw.net",
    "jtvnw.net",
    "live-video.net",
    "discord.gg",
    "discord.media",
    "discordapp.com",
    "discord.com",
    "zoom.us",
    "teams.microsoft.com",
    "skype.com",
    "meet.google.com",
    "webrtc",
    "stun.",
    "turn.",
    "kick.com",
    "restream.io",
    "riotgames.com",
    "pvp.net",
    "leagueoflegends.com",
    "valorant",
    "faceit.com",
    "ea.com",
    "battle.net",
    "blizzard.com",
)

REALTIME_PORTS = frozenset({1935, 3478, 3479, 5004, 8801, 9000, 27015, 27016})
