#!/bin/sh
# Keeps the newest dated Kiwix release of $EDITION in the library that
# kiwix-serve reads. Two stages, one per container of the wikipedia-refresh Job:
#
#   refresh.sh download   (curl image)        resolve, guard, download, verify
#   refresh.sh install    (kiwix-tools image) rename, add, drop the old book
#
# Inputs, all from the Job's env: EDITION (e.g. wikipedia_en_all_maxi), ZIM_DIR
# (the folder under download.kiwix.org/zim), DATA_DIR (the claim) and WORK_DIR
# (an emptyDir the two stages share).
#
# Never write a braced shell variable in this file. The apps Kustomization
# substitutes dollar-brace references at reconcile time and blanks any name it
# does not know; a bare dollar-name is left alone.
# pipefail: a curl that fails inside a pipeline must stop the script. Its
# partial output (the 301 answer's 162-byte length, an empty checksum) would
# otherwise look like a real value and discard a resumable .part of up to 127 GB.
set -eu
set -o pipefail

base=https://download.kiwix.org/zim/$ZIM_DIR
library=$DATA_DIR/library.xml
handoff=$WORK_DIR/name

log() { echo "wikipedia-refresh: $*"; }

# The ZIM downloaded last night may be in the library or merely on disk, if the
# install stage died between rename and add. Matching the file name is enough:
# the library records it as the book's path whatever format the file is in.
in_library() {
  [ -f "$library" ] && grep -qF "$1" "$library"
}

download() {
  cd "$DATA_DIR"
  rm -f "$handoff"

  # download.kiwix.org/zim/<edition>.zim answers 404 -- there is no undated
  # permalink -- so the newest release is the last dated name in the listing.
  # The pattern leaves out sibling editions such as wikipedia_en_100_full_*.
  listing=$(curl -fsSL --retry 5 --retry-all-errors "$base/")
  name=$(printf '%s\n' "$listing" \
    | grep -oE "href=\"$EDITION"'_[0-9]{4}-[0-9]{2}\.zim"' \
    | sed 's/^href="//; s/"$//' | sort -u | tail -n 1 || true)
  if ! printf '%s\n' "$name" | grep -Eqx "$EDITION"'_[0-9]{4}-[0-9]{2}\.zim'; then
    log "no dated release of $EDITION in $base/ (got '$name')" >&2
    exit 1
  fi
  log "newest release is $name"

  # Without this, every night would download 127 GB again.
  if in_library "$name"; then
    log "up to date: $name"
    exit 0
  fi

  if [ ! -f "$name" ]; then
    expected=$(curl -fsSL --retry 5 --retry-all-errors "$base/$name.sha256" | awk '{print $1; exit}')
    if ! printf '%s\n' "$expected" | grep -Eqx '[0-9a-f]{64}'; then
      log "no usable checksum at $base/$name.sha256 (got '$expected')" >&2
      exit 1
    fi

    size=$(curl -fsSIL --retry 5 --retry-all-errors "$base/$name" \
      | awk '/^HTTP\// { v = 0 } tolower($1) == "content-length:" { v = $2 } END { print v + 0 }')
    # The last Content-Length is the final response's; a missing one would
    # read as "the .part is larger than expected" and discard it.
    case $size in
      '' | *[!0-9]* | 0)
        log "could not read a positive Content-Length for $name (got '$size')" >&2
        exit 1
        ;;
    esac
    have=0
    if [ -f "$name.part" ]; then
      have=$(wc -c < "$name.part")
    fi
    if [ "$have" -gt "$size" ]; then
      log "discarding $name.part: $have bytes, larger than the $size expected"
      rm -f "$name.part"
      have=0
    fi
    if [ "$have" -lt "$size" ]; then
      log "downloading $name from byte $have of $size"
      # No progress meter: its \r updates never end a line, so the container
      # log grows one line past Loki's 256 KiB limit and Loki drops it.
      curl -fL --no-progress-meter -C - --retry 10 --retry-delay 30 --retry-all-errors \
        -o "$name.part" "$base/$name"
    else
      log "$name.part is already complete"
    fi

    actual=$(sha256sum "$name.part" | awk '{print $1}')
    # An unreadable file also yields an empty hash; that is not evidence the
    # .part is bad, so keep it.
    if ! printf '%s\n' "$actual" | grep -Eqx '[0-9a-f]{64}'; then
      log "could not checksum $name.part (got '$actual')" >&2
      exit 1
    fi
    if [ "$actual" != "$expected" ]; then
      log "checksum mismatch for $name: expected $expected, got $actual" >&2
      rm -f "$name.part"
      exit 1
    fi
    log "checksum verified"
  fi

  printf '%s\n' "$name" > "$handoff"
}

install() {
  if [ ! -s "$handoff" ]; then
    log "nothing to install"
    exit 0
  fi
  name=$(cat "$handoff")
  cd "$DATA_DIR"

  if [ -f "$name.part" ]; then
    mv "$name.part" "$name"
  fi
  if [ ! -f "$name" ]; then
    log "$name is missing" >&2
    exit 1
  fi

  kiwix-manage "$library" add "$DATA_DIR/$name"
  if ! in_library "$name"; then
    log "kiwix-manage did not record $name in $library" >&2
    exit 1
  fi

  # Every other book is an earlier release of this edition. Removing it from
  # the library comes before deleting its file, so kiwix-serve never reloads a
  # library that points at a missing ZIM.
  kiwix-manage "$library" show \
    | awk '$1 == "id:" { id = $2 } $1 == "path:" { print id, $2 }' > "$WORK_DIR/books"
  while read -r id path; do
    case $path in
      /*) ;;
      *) path=$DATA_DIR/$path ;;
    esac
    case $path in
      */$name) continue ;;
    esac
    log "removing the old book $id ($path)"
    kiwix-manage "$library" remove "$id"
    case $path in
      "$DATA_DIR"/*.zim) rm -f "$path" ;;
    esac
  done < "$WORK_DIR/books"

  # A .part left by an aborted run of an older release will never resume.
  find "$DATA_DIR/" -maxdepth 1 -name '*.zim.part' -exec rm -f {} +
  log "installed $name"
}

case $1 in
  download) download ;;
  install) install ;;
  *) echo "usage: refresh.sh download|install" >&2; exit 2 ;;
esac
