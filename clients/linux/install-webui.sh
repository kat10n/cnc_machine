#!/usr/bin/env bash
set -euo pipefail

if [[ ${1:-} == --help ]]; then
    printf 'Usage: bash install-webui.sh [http://host:port/]\n'
    exit 0
fi

if (( $# > 1 )); then
    printf 'Usage: bash install-webui.sh [http://host:port/]\n' >&2
    exit 2
fi

url=${1:-http://127.0.0.1:8000/}
origin='^https?://([a-zA-Z0-9._-]+|\[[0-9a-fA-F:]+\])(:([0-9]{1,5}))?/?$'
if [[ ! $url =~ $origin ]]; then
    printf 'Enter the server address in the form http://host:8000/.\n' >&2
    exit 2
fi
port=${BASH_REMATCH[3]}
if [[ -n $port ]] && (( 10#$port < 1 || 10#$port > 65535 )); then
    printf 'Port must be from 1 to 65535.\n' >&2
    exit 2
fi

command -v xdg-open >/dev/null || {
    printf 'Install xdg-utils to open the server in a browser.\n' >&2
    exit 1
}

data_dir="${XDG_DATA_HOME:-$HOME/.local/share}"
applications="$data_dir/applications"
package_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
client_dir="$data_dir/cnc-assistant"
exec_line="xdg-open $url"
terminal=false

if [[ -f "$package_dir/CNC-Technologist" ]]; then
    launcher="$client_dir/CNC-Technologist"
    # Characters below require extra escaping in the Desktop Entry Exec field.
    case "$launcher" in
        *['"%$`']*|*$'\n'*|*$'\r'*|*'\'*)
            printf 'Choose an XDG_DATA_HOME path without control or special characters.\n' >&2
            exit 2
            ;;
    esac
    mkdir -p -- "$client_dir"
    install -m 755 -- "$package_dir/CNC-Technologist" "$launcher"
    exec_line="\"$launcher\" -api $url"
    terminal=true
fi

mkdir -p -- "$applications"
file=$(mktemp "$applications/.cnc-assistant.XXXXXX")
trap 'rm -f -- "$file"' EXIT

cat > "$file" <<EOF
[Desktop Entry]
Type=Application
Name=ЧПУ.Технолог
Comment=Рабочее место технолога ЧПУ
Exec=$exec_line
Icon=applications-engineering
Terminal=$terminal
Categories=Office;
EOF

chmod 644 "$file"
mv -fT -- "$file" "$applications/cnc-assistant.desktop"
trap - EXIT
printf 'CNC Assistant: %s\n' "$url"
