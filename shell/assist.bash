# Loaded only for opted-in TermSpace Bash panes. Existing startup files stay intact.
if [[ $- == *i* && $BASH_VERSION == 5.2.* && -n ${TERMSPACE_ASSIST_PID-} ]]; then
    if enable -f "${BASH_SOURCE[0]%/*}/assist.so" termspace_assist 2>/dev/null; then
        builtin termspace_assist init "$TERMSPACE_ASSIST_PID" "${TERMSPACE_ASSIST_HISTORY-0}"
    fi
fi
unset TERMSPACE_ASSIST_PID TERMSPACE_ASSIST_HISTORY
if [[ -r ~/.bashrc ]]; then
    source ~/.bashrc
fi
if [[ -z ${BLE_VERSION-} && $(type -t termspace_assist) == builtin ]]; then
    case $(declare -p PROMPT_COMMAND 2>/dev/null) in
        'declare -'*[Arxn]*' PROMPT_COMMAND='*) ;;
        *)
            if builtin termspace_assist start; then
                PROMPT_COMMAND=("builtin termspace_assist prompt" "${PROMPT_COMMAND[@]}")
            fi
            ;;
    esac
fi
