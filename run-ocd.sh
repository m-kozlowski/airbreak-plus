#!/bin/bash

interfaces=(stlink jlink)   # the default first

usage() {
    local IFS='|'
    echo "Usage: $0 [-s SERIAL] [--interface ${interfaces[*]}] [--jlink] [-c \"COMMAND ARGS\"]... [config]"
    echo "       $0 --list-interfaces"
}

adapter_serial=
interface=${interfaces[0]}
commands=()
positional=()
while (( $# > 0 )); do
    case "$1" in
        -s)
            (( $# >= 2 )) || { usage >&2; exit 2; }
            adapter_serial=$2
            shift 2
            ;;
        --interface)
            (( $# >= 2 )) || { usage >&2; exit 2; }
            interface=$2
            shift 2
            ;;
        --jlink)
            interface=jlink
            shift
            ;;
        --list-interfaces)
            printf '%s\n' "${interfaces[@]}"
            exit 0
            ;;
        -c)
            (( $# >= 2 )) || { usage >&2; exit 2; }
            commands+=("$2")
            shift 2
            ;;
        -h)
            usage
            exit 0
            ;;
        -*)
            usage >&2
            exit 2
            ;;
        *)
            positional+=("$1")
            shift
            ;;
    esac
done
(( ${#positional[@]} <= 1 )) || { usage >&2; exit 2; }
cfg=${positional[0]:-airsense}
[[ -f "tcl/${cfg}.cfg" ]] || { echo "No configuration tcl/${cfg}.cfg" >&2; usage >&2; exit 2; }

known=
for name in "${interfaces[@]}"; do
    [[ $name == "$interface" ]] && known=1
done
[[ -n "$known" ]] || { usage >&2; exit 2; }

adapter_filter() {
    case "$interface" in
        stlink) echo 'ST-?Link' ;;
        jlink) echo 'J-Link|SEGGER' ;;
    esac
}

adapter_available() {
    lsusb | grep -qiE "$(adapter_filter)"
}

# WSL2
if [[ $(uname -r) == *microsoft-standard-WSL2* ]]; then
    if [[ -n "$adapter_serial" ]] || ! adapter_available; then
        ./usbattach.sh "$(adapter_filter)" || exit
    fi
    adapter_available || { echo "No $interface adapter available in WSL" >&2; exit 1; }
fi

case "$interface" in
    stlink)
        openocd_args=(-f interface/stlink.cfg -c '
            if {[adapter name] eq "hla"} {
                transport select hla_swd
            } elseif {[lsearch -exact [transport list] dapdirect_swd] >= 0} {
                transport select dapdirect_swd
            } else {
                transport select swd
            }')
        ;;
    jlink)
        openocd_args=(-f interface/jlink.cfg -c "transport select swd")
        ;;
esac
if [[ -n "$adapter_serial" ]]; then
    openocd_args+=(-c "adapter serial $adapter_serial")
fi
if (( ${#commands[@]} )); then
    # A deferred command starts after all -c scripts. Guard shutdown inside
    # the same Tcl script as well as commands passed with a separate -c.
    openocd_args+=(-d1 -c '
        proc run_ocd_check_pending {} {
            if {[info exists ::run_ocd_batch] && [dict size $::run_ocd_batch]} {
                error "[dict keys $::run_ocd_batch] must be the last command. OpenOCD exits automatically on success."
            }
        }
        local proc shutdown {args} {
            run_ocd_check_pending
            upcall shutdown {*}$args
        }
        set ::run_ocd_batch {}')
fi
openocd_args+=(-f "tcl/${cfg}.cfg")
for command in "${commands[@]}"; do
    openocd_args+=(-c run_ocd_check_pending -c "$command")
done
if (( ${#commands[@]} )); then
    # Deferred operations own shutdown so failures can keep a recovery console.
    openocd_args+=(-c '
        if {[dict size $::run_ocd_batch] == 0} {shutdown}
        unset ::run_ocd_batch')
fi

openocd "${openocd_args[@]}"
