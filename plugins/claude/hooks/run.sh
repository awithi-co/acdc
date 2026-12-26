# Sourced by the commands in hooks.json with $action set to start, watch, rearm or end.
# They source it instead of running it because a further shell would cost a process
# and, in Git Bash, break the parent chain through which hook.py finds its CLI.
#
# Python starts only when there is something to do, and never through a Windows app
# execution alias (WindowsApps): each launch of one can make Windows check the
# package for updates, and these events fire on every tool call.

if [ "$action" = rearm ]; then
    # A watcher that delivered a message leaves a marker (lifecycle.py). Without one,
    # a watcher is still waiting, or the next prompt starts one.
    if [ -n "$CLAUDE_PLUGIN_DATA" ]; then
        set -- "$CLAUDE_PLUGIN_DATA"/rearm-*
        [ -e "$1" ] || exit 0
    fi
    action=watch
fi

# The MCP server records the interpreter that uv chose for it.
if [ -r "$CLAUDE_PLUGIN_DATA/python" ]; then
    IFS= read -r python <"$CLAUDE_PLUGIN_DATA/python"
    [ -x "$python" ] && exec "$python" "$CLAUDE_PLUGIN_ROOT/mcp/hook.py" "$action" --agent claude
fi

# Before the server's first start, or after that interpreter was removed.
set -f
IFS=:
for name in python3 python; do
    for dir in $PATH; do
        case $dir in *[Ww]indows[Aa]pps*) continue ;; esac
        [ -f "$dir/$name" ] && [ -x "$dir/$name" ] &&
            exec "$dir/$name" "$CLAUDE_PLUGIN_ROOT/mcp/hook.py" "$action" --agent claude
    done
done
reason="ACDC: Python 3.11+ is required on PATH (a Microsoft Store alias is not used); install it and reopen this session."
echo "$reason" >&2
[ "$action" = start ] && echo "{\"systemMessage\": \"$reason\"}" # As in hook.py.
exit 0
