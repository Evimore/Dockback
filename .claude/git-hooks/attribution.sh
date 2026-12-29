#!/bin/sh
# Keeps attribution lines of coding tools out of the history (see CONTRIBUTING.md): Co-authored-by and
# "Generated with" lines, session links, commits made under a tool's address, and branches named after one.
#
#   attribution.sh strip FILE      remove such lines from a commit message (the commit-msg hook)
#   attribution.sh commits RANGE   check the commits in a git range, or --all for every commit
#   attribution.sh text            check standard input, such as a pull request's description
#   attribution.sh branch NAME     check a branch name
set -eu

pattern='^[[:space:]]*(co-authored-by:.*(claude|anthropic)|claude-session:)|generated (with|by) \[?claude code|claude\.ai/code/session_|claude\.com/claude-code'
address='noreply@anthropic\.com'

case ${1:-} in
strip)
	msg=$2
	if grep -qiE "$pattern" "$msg"; then
		# Drop the lines, and the blank lines they leave at the end.
		grep -viE "$pattern" "$msg" | awk 'NF { for (; n > 0; n--) print ""; print; next } { n++ }' >"$msg.tmp" || true
		mv "$msg.tmp" "$msg"
	fi
	for who in AUTHOR COMMITTER; do
		if git var "GIT_${who}_IDENT" | grep -qiE "$address"; then
			echo "This commit would be made under a tool's address ($(git var "GIT_${who}_IDENT" | sed 's/ [0-9]* [-+][0-9]*$//'))." >&2
			echo "Set GIT_AUTHOR_NAME, GIT_AUTHOR_EMAIL, GIT_COMMITTER_NAME and GIT_COMMITTER_EMAIL to your own" >&2
			echo "name and email, then commit again." >&2
			exit 1
		fi
	done
	;;
commits)
	range=$2
	[ "$range" = --all ] && range=HEAD
	status=0
	for c in $(git rev-list "$range"); do
		who=$(git log -1 --format='%an <%ae>, committed by %cn <%ce>' "$c")
		if echo "$who" | grep -qiE "$address"; then
			echo "$(git log -1 --format='%h %s' "$c"): made under a tool's address ($who)"
			status=1
		fi
		lines=$(git log -1 --format=%B "$c" | grep -iE "$pattern" || true)
		if [ -n "$lines" ]; then
			echo "$(git log -1 --format='%h %s' "$c"): attribution in the message:"
			echo "$lines" | sed 's/^/    /'
			status=1
		fi
	done
	if [ $status -ne 0 ]; then
		echo "Remove these lines and commit under your own name (see CONTRIBUTING.md)."
	fi
	exit $status
	;;
text)
	lines=$(grep -iE "$pattern" || true)
	if [ -n "$lines" ]; then
		echo "Attribution lines of a tool found. Remove them (see CONTRIBUTING.md):"
		echo "$lines" | sed 's/^/    /'
		exit 1
	fi
	;;
branch)
	if echo "$2" | grep -qiE '^claude/'; then
		echo "The branch $2 is named after a tool. Name it after what it builds, such as fix-restart-check," \
			"and open the pull request from there (see CONTRIBUTING.md)."
		exit 1
	fi
	;;
*)
	echo "usage: $0 strip FILE | commits RANGE|--all | text | branch NAME" >&2
	exit 2
	;;
esac
