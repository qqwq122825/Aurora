# Sourced by aurora and clang-module. Never forward arbitrary -mllvm
# arguments to the host toolchain or enable a whole module implicitly.
hikari_steps=
unset AURORA_FROM_MARKERS AURORA_SINGLE_MARKED
hikari_option() {
    local step=
    case "$1" in
        --from-markers)
            [[ -z ${AURORA_FROM_MARKERS+x} ]] || usage
            export AURORA_FROM_MARKERS=1; return;;
        -enable-subobf) step=sub;;
        -enable-splitobf) step=split;;
        -enable-cffobf) step=fla;;
        -enable-funcwra) step=fw;;
        -sub_ops=*)
            [[ -z ${AURORA_SUB_OPS+x} && -n ${1#*=} ]] || usage
            export AURORA_SUB_OPS=${1#*=}; return;;
        -split_num=*)
            [[ -z ${AURORA_SPLIT_NUM+x} && ${1#*=} =~ ^([1-9]|10)$ ]] || usage
            export AURORA_SPLIT_NUM=${1#*=}; return;;
        -fw_times=*)
            [[ -z ${AURORA_FW_TIMES+x} && ${1#*=} =~ ^[1-4]$ ]] || usage
            export AURORA_FW_TIMES=${1#*=}; return;;
        -fw_prob=*)
            [[ -z ${AURORA_FW_PROB+x} && ${1#*=} =~ ^([0-9]|[1-9][0-9]|100)$ ]] || usage
            export AURORA_FW_PROB=${1#*=}; return;;
        *) usage;;
    esac
    [[ -z ${AURORA_PASSES+x} && ,$hikari_steps, != *,"$step",* ]] || usage
    hikari_steps="${hikari_steps:+$hikari_steps,}$step"
}

hikari_select() {
    if [[ $1 == single-marked ]]; then
        [[ -z ${AURORA_FROM_MARKERS+x} && -z $hikari_steps && -z ${AURORA_PASSES+x} &&
            -z ${AURORA_SUB_OPS+x} && -z ${AURORA_SPLIT_NUM+x} &&
            -z ${AURORA_FW_PROB+x} && -z ${AURORA_FW_TIMES+x} ]] || {
            echo '--single-marked takes no other selector or step override.' >&2
            exit 2
        }
        export AURORA_SINGLE_MARKED=1
        return 0
    fi
    if [[ -n ${AURORA_FROM_MARKERS:-} ]]; then
        [[ $1 == only && -z $hikari_steps && -z ${AURORA_PASSES+x} &&
            -z ${AURORA_SUB_OPS+x} && -z ${AURORA_SPLIT_NUM+x} &&
            -z ${AURORA_FW_PROB+x} && -z ${AURORA_FW_TIMES+x} ]] || {
            echo '--from-markers requires --only or --signature without step overrides.' >&2
            exit 2
        }
    fi
    [[ -n $hikari_steps ]] || return 0
    if [[ $1 == caller && $hikari_steps == fw ]]; then
        # --caller already creates the fw-only plan, never a definition wrapper.
        return 0
    fi
    [[ $1 == only && ,$hikari_steps, != *,fw,* ]] || {
        echo 'Specify --only SYMBOL or --signature TEXT for numeric steps or --caller SYMBOL for -enable-funcwra.' >&2
        exit 2
    }
    export AURORA_PASSES=$hikari_steps
}

# A prebuilt plugin from before this option would silently use --only defaults.
verify_marker_profile() {
    if [[ -n ${AURORA_SINGLE_MARKED:-} ]]; then
        [[ $(grep -c '^Aurora .* source=' "$1") == 1 ]] &&
            grep -q '^Aurora .* selection=single-marked profile=markers source=only$' "$1" || {
            echo 'Missing --single-marked confirmation. Rebuild the Aurora plugin.' >&2
            exit 1
        }
        return 0
    fi
    [[ -n ${AURORA_FROM_MARKERS:-} ]] || return 0
    [[ $(grep -c '^Aurora .* source=' "$1") == 1 ]] &&
        grep -q '^Aurora .* profile=markers source=only$' "$1" || {
        echo 'Missing single marker profile. Rebuild the Aurora plugin.' >&2
        exit 1
    }
}
