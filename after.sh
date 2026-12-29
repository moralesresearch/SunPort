#!/bin/bash
# This file and its contents are supplied under the terms of the Common
# Development and Distribution License ("CDDL"), version 1.0. You may only use
# this file in accordance with the terms of version 1.0 of the CDDL. A full
# copy is in the LICENSE file that comes with this source.
#
# Copyright 2026 Abdon Morales
# SPDX-License-Identifier: CDDL-1.0

# Show the ported desktop: run it on a virtual screen and take a picture.
P=/opt/opensun L=/opt/local
export DISPLAY=:98 HOME=/var/tmp/demo XDG_DATA_DIRS=$P/share:$L/share PATH=$P/bin:$PATH NO_AT_BRIDGE=1
mkdir -p $HOME /var/tmp/fb
for p in dbus dejavu-ttf gnome-icon-theme hicolor-icon-theme; do pkgin -y install $p >/var/tmp/p.log 2>&1 || { echo "demo: no $p"; tail -5 /var/tmp/p.log; }; done
quiet() { "$@" >/var/tmp/q.log 2>&1 || { echo "demo: failed: $*"; tail -3 /var/tmp/q.log; }; }

# What install scripts do on a real system: caches, and GConf's defaults.
quiet glib-compile-schemas $P/share/glib-2.0/schemas
quiet fc-cache -f
quiet gdk-pixbuf-query-loaders --update-cache
quiet gtk-query-immodules-2.0 --update-cache
export GCONF_CONFIG_SOURCE=$(gconftool-2 --get-default-source)
quiet gconftool-2 --makefile-install-rule $P/share/gconf/schemas/*.schemas
quiet gconftool-2 --direct --config-source="$GCONF_CONFIG_SOURCE" --load $P/share/gnome-panel2/panel-default-setup.entries /apps/panel
# The desktop's own defaults: theme, icons, background.
for e in $P/share/voltos-gnome2/voltos-gnome2.entries "${SUNPORT_RECIPES:-../voltos/packages}/opensun-gnome2/voltos-gnome2.entries"; do
    [ -f "$e" ] || continue
    sed "s|/usr/share/|$P/share/|g" "$e" >/var/tmp/defaults.entries
    quiet gconftool-2 --direct --config-source="$GCONF_CONFIG_SOURCE" --load /var/tmp/defaults.entries
    break
done
unset GCONF_CONFIG_SOURCE

Xvfb :98 -screen 0 1280x800x24 -fbdir /var/tmp/fb >/dev/null 2>&1 & x=$!
sleep 3
eval $(dbus-launch --sh-syntax)
echo "demo: session bus: $(gdbus call --session --dest org.freedesktop.DBus --object-path / --method org.freedesktop.DBus.GetId 2>&1)"
if ! gdbus call --session --dest org.freedesktop.DBus --object-path / --method org.freedesktop.DBus.GetId >/dev/null 2>&1; then
    dbus-send --session --print-reply --dest=org.freedesktop.DBus / org.freedesktop.DBus.GetId 2>&1 | tail -2
    calls=so_socket,connect,send,sendmsg,recv,recvmsg,read,write,close,ucredsys,getsockopt,setsockopt,accept
    truss -f -t $calls -v sendmsg,recvmsg -p $DBUS_SESSION_BUS_PID 2>results/logs/demo-bus-truss.log & tr=$!
    sleep 1
    G_DBUS_DEBUG=authentication truss -f -t $calls -v sendmsg,recvmsg \
        gdbus call --session --dest org.freedesktop.DBus --object-path / --method org.freedesktop.DBus.GetId >results/logs/demo-gdbus-truss.log 2>&1
    kill $tr
fi
pids=
run() {
    command -v "$1" >/dev/null || [ -x "$1" ] || { echo "demo: no $1"; return; }
    n=${1##*/}; "$@" >results/logs/demo-$n.log 2>&1 & p=$!; pids="$pids $p"; sleep ${W:-5}
    kill -0 $p 2>/dev/null && echo "demo: $n runs" || { echo "demo: $n exited"; tail -5 results/logs/demo-$n.log; }
}
shot() { python3 xwd2png.py /var/tmp/fb/Xvfb_screen0 results/$1.png && ls -l results/$1.png; }
run $(ls $P/lib/gnome-settings-daemon*/gnome-settings-daemon $P/lib*/gnome-settings-daemon $P/bin/gnome-settings-daemon 2>/dev/null | head -1)
run metacity
W=12 run gnome-panel
W=8 run nautilus --no-default-window
shot desktop
run nautilus --no-desktop --browser $P/share
run gnome-terminal --disable-factory
run gedit; run gcalctool; run eog; run gnome-system-monitor
shot applications
kill $pids 2>/dev/null; kill $DBUS_SESSION_BUS_PID $x 2>/dev/null
