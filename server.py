#!/usr/bin/env python3
"""Tiny LAN server for Signal practice rooms; Python standard library only."""
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse
import json
import unicodedata
import os
import socket
import time
from threading import Lock

ROOT = Path(__file__).resolve().parent
ROOMS = {}
ANSWER_KEYS = {}
BONUS_KEYS = {}
ROOM_LOCK = Lock()

def bump_revision(room):
    room["revision"] = int(room.get("revision", 0)) + 1

MAX_TEAMS = 8

def valid_team(room, team):
    return isinstance(team, int) and 0 <= team < len(room.get("teams", []))

def expire_room_timers(room, now=None):
    now = time.time() if now is None else now
    changed = False
    is_bonus = room.get("questionPhase") == "bonus"
    buzz_deadline = room.get("buzzDeadline")
    floor_open = not is_bonus and room.get("stage") == "game" and room.get("readComplete") and room.get("buzzedTeam") is None
    # The floor was given up after a buzz, so the other team gets a fresh window.
    if floor_open and buzz_deadline is None and not room.get("buzzLocked"):
        room["buzzDeadline"] = now + 5
        changed = True
    if floor_open and buzz_deadline and now >= buzz_deadline and not room.get("buzzLocked"):
        room["buzzLocked"] = True
        changed = True
    answer_deadline = room.get("answerDeadline")
    answer_active = bool(room.get("buzzedBy")) if not is_bonus else valid_team(room, room.get("bonusTeam"))
    if answer_deadline and answer_active and now >= answer_deadline:
        team = room.get("bonusTeam") if is_bonus else room.get("buzzedTeam")
        q_index = room.get("qIndex", 0)
        player_id = room.get("buzzedBy") if not is_bonus else None
        player_name = room.get("buzzedPlayer") if not is_bonus else room.get("teams", [{}])[team].get("name", "Bonus team")
        if valid_team(room, team):
            if not is_bonus and team not in room.setdefault("lockedTeams", []):
                room["lockedTeams"].append(team)
            room["lastResult"] = {
                "qIndex": q_index, "phase": "bonus" if is_bonus else "tossup",
                "team": team, "playerId": player_id,
                "playerName": player_name or "Player", "submitted": "",
                "submittedDisplay": "No answer — time expired", "correct": False,
                "timedOut": True,
            }
            room.setdefault("log", []).append(room["lastResult"])
        if not is_bonus:
            room["buzzedTeam"] = None
            room["buzzedBy"] = None
            room["buzzedPlayer"] = None
        else:
            room["bonusComplete"] = True
        room["answerDeadline"] = None
        room["answerSeconds"] = None
        room["reading"] = False
        changed = True
    if changed:
        bump_revision(room)
    return changed

def answer_seconds(room, keys):
    order = room.get("questionOrder", [])
    q_index = room.get("qIndex", 0)
    key_index = order[q_index] if q_index < len(order) else -1
    key = keys[key_index] if isinstance(key_index, int) and 0 <= key_index < len(keys) else {}
    phase = str(key.get("phase", room.get("questionPhase", "tossup"))).lower()
    if phase == "bonus":
        return 20
    return 3 if key.get("type") == "mc" else 7

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args))

    def end_headers(self):
        if not urlparse(self.path).path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        super().end_headers()

    def send_json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/api/rooms/"):
            code = path.rsplit("/", 1)[-1].upper()
            with ROOM_LOCK:
                room = ROOMS.get(code)
                if room:
                    expire_room_timers(room)
                return self.send_json(room if room else {"error": "Room not found"}, 200 if room else 404)
        return super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        if not path.startswith("/api/rooms/"):
            return self.send_json({"error": "Not found"}, 404)
        parts = path.strip("/").split("/")
        code = parts[2].upper() if len(parts) >= 3 else ""
        action = parts[3] if len(parts) >= 4 else ""
        if action == "clear-buzz":
            with ROOM_LOCK:
                room = ROOMS.get(code)
                if not room:
                    return self.send_json({"error": "Room not found"}, 404)
                room["buzzedTeam"] = None
                room["buzzedBy"] = None
                room["buzzedPlayer"] = None
                room["reading"] = False
                room["answerDeadline"] = None
                room["answerSeconds"] = None
                bump_revision(room)
                return self.send_json({"ok": True, "room": room})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length)) if length else {}
        except (ValueError, json.JSONDecodeError):
            return self.send_json({"error": "Invalid JSON"}, 400)
        if action in ("read-start", "read-pause"):
            with ROOM_LOCK:
                room = ROOMS.get(code)
                if not room:
                    return self.send_json({"error": "Room not found"}, 404)
                if payload.get("moderatorId") != room.get("moderatorId"):
                    return self.send_json({"error": "Only the moderator can control reading"}, 403)
                if action == "read-start" and room.get("buzzedTeam") is None:
                    room["reading"] = True
                    room["readComplete"] = False
                    room["buzzDeadline"] = None
                    room["buzzLocked"] = False
                    room["answerDeadline"] = None
                    room["answerSeconds"] = None
                    if not payload.get("resume"):
                        room["revealedWords"] = 0
                    room["readSession"] = room.get("readSession", 0) + 1
                else:
                    room["reading"] = False
                bump_revision(room)
                return self.send_json({"ok": True, "room": room})
        if action == "join":
            with ROOM_LOCK:
                room = ROOMS.get(code)
                if not room:
                    return self.send_json({"error": "Room not found"}, 404)
                expire_room_timers(room)
                try:
                    team = int(payload.get("team"))
                except (TypeError, ValueError):
                    return self.send_json({"error": "Invalid team"}, 400)
                player_id = str(payload.get("playerId", ""))
                name = str(payload.get("name", "Player"))[:20] or "Player"
                if not valid_team(room, team) or not player_id:
                    return self.send_json({"error": "Choose a valid team"}, 400)
                current = next((i for i, t in enumerate(room["teams"]) if any(p.get("id") == player_id for p in t["players"])), None)
                if current is not None and current != team and room.get("stage") != "lobby":
                    return self.send_json({"error": "You can only switch teams in the lobby"}, 409)
                for current_team in room["teams"]:
                    current_team["players"] = [p for p in current_team["players"] if p.get("id") != player_id]
                room["teams"][team]["players"].append({"id": player_id, "name": name})
                bump_revision(room)
                return self.send_json({"ok": True, "room": room})
        if action == "buzz":
            with ROOM_LOCK:
                room = ROOMS.get(code)
                if not room:
                    return self.send_json({"error": "Room not found"}, 404)
                expire_room_timers(room)
                try:
                    team = int(payload.get("team"))
                except (TypeError, ValueError):
                    return self.send_json({"error": "Invalid team"}, 400)
                player_id = payload.get("playerId")
                player_team = next((i for i, t in enumerate(room["teams"]) if any(p.get("id") == player_id for p in t["players"])), None)
                if player_team is not None:
                    team = player_team
                elif valid_team(room, team) and player_id:
                    # A valid joined client may reconnect after a roster update; restore its room entry.
                    room["teams"][team]["players"].append({"id": player_id, "name": str(payload.get("playerName", "Player"))[:20]})
                    player_team = team
                is_member = player_team is not None
                buzz_window_open = not room.get("readComplete") or not room.get("buzzLocked")
                claimed = room.get("stage") == "game" and room.get("buzzedTeam") is None and team not in room.get("lockedTeams", []) and is_member and buzz_window_open
                if claimed:
                    room["buzzedTeam"] = team
                    room["buzzedBy"] = player_id
                    room["buzzDeadline"] = None  # stop the buzz window
                    player = next(p for p in room["teams"][team]["players"] if p.get("id") == player_id)
                    room["buzzedPlayer"] = player.get("name", payload.get("playerName", "Player"))
                    room["reading"] = False
                    keys = ANSWER_KEYS.get(code, [])
                    seconds = answer_seconds(room, keys)
                    room["answerSeconds"] = seconds
                    room["answerDeadline"] = time.time() + seconds
                    bump_revision(room)
                    reason = None
                elif not is_member:
                    reason = "You are not registered in this room. Leave and rejoin the room."
                elif team in room.get("lockedTeams", []):
                    reason = "Your team is locked out for this question."
                elif not buzz_window_open:
                    reason = "The five-second buzz window has closed."
                else:
                    reason = "Another player has already buzzed."
                return self.send_json({"claimed": claimed, "reason": reason, "room": room})
        if action == "answer":
            with ROOM_LOCK:
                room = ROOMS.get(code)
                if not room:
                    return self.send_json({"error": "Room not found"}, 404)
                expire_room_timers(room)
                phase = room.get("questionPhase", "tossup")
                q_index = room.get("qIndex", 0)
                if phase == "bonus":
                    try:
                        team = int(payload.get("team"))
                    except (TypeError, ValueError):
                        return self.send_json({"error": "Choose a valid team"}, 400)
                    player_id = payload.get("playerId")
                    bonus_team = room.get("bonusTeam")
                    is_member = valid_team(room, team) and any(p.get("id") == player_id for p in room["teams"][team]["players"])
                    if team != bonus_team or not is_member or not room.get("answerDeadline"):
                        return self.send_json({"error": "The bonus team does not have an active answer window", "room": room}, 409)
                    keys = BONUS_KEYS.get(code, [])
                    key_index = room.get("bonusQuestionIndex")
                    if not isinstance(key_index, int) or key_index < 0 or key_index >= len(keys):
                        return self.send_json({"error": "Paired bonus key missing"}, 400)
                    key = keys[key_index]
                    answering_team = bonus_team
                    player = next(p for p in room["teams"][team]["players"] if p.get("id") == player_id)
                    player_name = player.get("name", "Player")
                else:
                    if room.get("buzzedBy") != payload.get("playerId") or room.get("buzzedTeam") != payload.get("team") or not room.get("answerDeadline"):
                        return self.send_json({"error": "Answer time expired or this player does not have the floor", "room": room}, 409)
                    keys = ANSWER_KEYS.get(code, [])
                    order = room.get("questionOrder", list(range(len(keys))))
                    if q_index >= len(order) or not isinstance(order[q_index], int) or order[q_index] < 0 or order[q_index] >= len(keys):
                        return self.send_json({"error": "Question key missing"}, 400)
                    key = keys[order[q_index]]
                    answering_team = room["buzzedTeam"]
                    player_id = payload.get("playerId")
                    player_name = room.get("buzzedPlayer", "Player")
                if key.get("type") == "mc":
                    choices = key.get("choices", [])
                    correct_index = key.get("answerIndex")
                    if isinstance(payload.get("answerIndex"), int):
                        submitted = payload.get("answerIndex")
                        correct = submitted == correct_index
                        submitted_display = choices[submitted] if 0 <= submitted < len(choices) else ""
                    else:
                        submitted = str(payload.get("answer", ""))[:120]
                        submitted_display = submitted
                        normalize = lambda value: "".join(ch.lower() for ch in unicodedata.normalize("NFKD", str(value)) if ch.isalnum())
                        correct_choice = choices[correct_index] if isinstance(correct_index, int) and 0 <= correct_index < len(choices) else ""
                        submitted_normalized = normalize(submitted)
                        correct_letter = "WXYZ"[correct_index].lower() if isinstance(correct_index, int) and 0 <= correct_index < 4 else ""
                        correct = bool(submitted_normalized) and (submitted_normalized == normalize(correct_choice) or submitted_normalized == correct_letter)
                else:
                    submitted = payload.get("answer", "")
                    submitted_display = str(submitted)[:120]
                    normalize = lambda value: "".join(ch.lower() for ch in unicodedata.normalize("NFKD", str(value)) if ch.isalnum())
                    correct = bool(normalize(submitted)) and normalize(submitted) == normalize(key.get("answer", ""))
                room["reading"] = False
                room["answerDeadline"] = None
                room["answerSeconds"] = None
                room["lastResult"] = {"qIndex": q_index, "phase": phase, "team": answering_team, "playerId": player_id, "playerName": player_name, "submitted": submitted, "submittedDisplay": submitted_display, "correct": correct}
                room.setdefault("log", []).append(room["lastResult"])
                if correct:
                    room["teams"][answering_team]["score"] += 10 if phase == "bonus" else 4
                if phase == "bonus":
                    room["bonusComplete"] = True
                elif not correct:
                    if answering_team not in room.setdefault("lockedTeams", []):
                        room["lockedTeams"].append(answering_team)
                    room["buzzedTeam"] = None
                    room["buzzedBy"] = None
                    room["buzzedPlayer"] = None
                bump_revision(room)
                return self.send_json({"ok": True, "room": room})
        if action == "override":
            with ROOM_LOCK:
                room = ROOMS.get(code)
                if not room:
                    return self.send_json({"error": "Room not found"}, 404)
                if payload.get("moderatorId") != room.get("moderatorId"):
                    return self.send_json({"error": "Only the moderator can override"}, 403)
                result = room.get("lastResult")
                if not result or result.get("qIndex") != room.get("qIndex"):
                    return self.send_json({"error": "No answer to override"}, 409)
                desired = bool(payload.get("correct"))
                if desired != result.get("correct"):
                    team = result["team"]
                    points = 10 if result.get("phase") == "bonus" else 4
                    room["teams"][team]["score"] = max(0, room["teams"][team]["score"] + (points if desired else -points))
                    result["correct"] = desired
                    result["overridden"] = True
                    if result.get("phase") == "bonus":
                        room["bonusComplete"] = True
                        room["answerDeadline"] = None
                        room["answerSeconds"] = None
                    elif desired:
                        room["lockedTeams"] = [t for t in room.get("lockedTeams", []) if t != team]
                        room["buzzedTeam"] = team
                        room["buzzedBy"] = result["playerId"]
                        room["buzzedPlayer"] = result["playerName"]
                        room["answerDeadline"] = None
                        room["answerSeconds"] = None
                    else:
                        if team not in room.setdefault("lockedTeams", []):
                            room["lockedTeams"].append(team)
                        room["buzzedTeam"] = None
                        room["buzzedBy"] = None
                        room["buzzedPlayer"] = None
                        room["answerDeadline"] = None
                        room["answerSeconds"] = None
                bump_revision(room)
                return self.send_json({"ok": True, "room": room})
        if action == "score":
            try:
                team, points = int(payload["team"]), int(payload["points"])
            except (ValueError, KeyError, TypeError):
                return self.send_json({"error": "Invalid score"}, 400)
            with ROOM_LOCK:
                room = ROOMS.get(code)
                if not room or not valid_team(room, team):
                    return self.send_json({"error": "Room not found"}, 404)
                if payload.get("hostId") != room.get("hostId"):
                    return self.send_json({"error": "Only the host can adjust scores"}, 403)
                room["teams"][team]["score"] = max(0, room["teams"][team]["score"] + points)
                if points > 0:
                    room["lockedTeams"] = [t for t in room.get("lockedTeams", []) if t != team]
                    room["buzzedTeam"] = None
                    room["buzzedBy"] = None
                    room["buzzedPlayer"] = None
                    room["answerDeadline"] = None
                    room["answerSeconds"] = None
                bump_revision(room)
                return self.send_json({"ok": True, "room": room})
        if action == "add-team":
            with ROOM_LOCK:
                room = ROOMS.get(code)
                if not room:
                    return self.send_json({"error": "Room not found"}, 404)
                if payload.get("hostId") != room.get("hostId"):
                    return self.send_json({"error": "Only the host can add teams"}, 403)
                if room.get("stage") != "lobby" or len(room["teams"]) >= MAX_TEAMS:
                    return self.send_json({"error": f"Teams can be added in the lobby, up to {MAX_TEAMS}", "room": room}, 409)
                name = str(payload.get("name", "")).strip()[:24] or f"Team {len(room['teams']) + 1}"
                room["teams"].append({"name": name, "score": 0, "players": []})
                bump_revision(room)
                return self.send_json({"ok": True, "room": room})
        if action == "remove-team":
            with ROOM_LOCK:
                room = ROOMS.get(code)
                if not room:
                    return self.send_json({"error": "Room not found"}, 404)
                if payload.get("hostId") != room.get("hostId"):
                    return self.send_json({"error": "Only the host can remove teams"}, 403)
                team = payload.get("team")
                if room.get("stage") != "lobby" or len(room["teams"]) <= 2 or not valid_team(room, team) or room["teams"][team]["players"]:
                    return self.send_json({"error": "Only an empty team can be removed, and two teams must remain", "room": room}, 409)
                room["teams"].pop(team)
                bump_revision(room)
                return self.send_json({"ok": True, "room": room})
        if action == "set-speed":
            with ROOM_LOCK:
                room = ROOMS.get(code)
                if not room:
                    return self.send_json({"error": "Room not found"}, 404)
                if payload.get("hostId") != room.get("hostId"):
                    return self.send_json({"error": "Only the host can change the reading speed"}, 403)
                wpm = payload.get("wpm")
                if not isinstance(wpm, int) or not 90 <= wpm <= 300:
                    return self.send_json({"error": "Speed must be 90 to 300 words per minute"}, 400)
                room["readWpm"] = wpm
                bump_revision(room)
                return self.send_json({"ok": True, "room": room})
        if action in ("finish", "summary-override", "summary-score", "new-game"):
            with ROOM_LOCK:
                room = ROOMS.get(code)
                if not room:
                    return self.send_json({"error": "Room not found"}, 404)
                if payload.get("userId") not in (room.get("hostId"), room.get("moderatorId")):
                    return self.send_json({"error": "Only the host or moderator can do that"}, 403)
                needed = "game" if action == "finish" else "summary"
                if room.get("stage") != needed:
                    return self.send_json({"error": "The game has moved on", "room": room}, 409)
                if action == "finish":
                    room.update(stage="summary", reading=False, buzzDeadline=None, answerDeadline=None, answerSeconds=None, buzzedTeam=None, buzzedBy=None, buzzedPlayer=None)
                elif action == "summary-score":
                    team, points = payload.get("team"), payload.get("points")
                    if not valid_team(room, team) or not isinstance(points, int):
                        return self.send_json({"error": "Invalid score"}, 400)
                    room["teams"][team]["score"] = max(0, room["teams"][team]["score"] + points)
                elif action == "summary-override":
                    log, index = room.get("log", []), payload.get("index")
                    if not isinstance(index, int) or not 0 <= index < len(log):
                        return self.send_json({"error": "Ruling not found"}, 400)
                    entry, desired = log[index], bool(payload.get("correct"))
                    if desired != entry["correct"]:
                        if desired and any(e["correct"] and e["qIndex"] == entry["qIndex"] and e["phase"] == entry["phase"] for e in log):
                            return self.send_json({"error": "That question already has a correct answer. Mark it incorrect first."}, 409)
                        points = 10 if entry["phase"] == "bonus" else 4
                        team = entry["team"]
                        room["teams"][team]["score"] = max(0, room["teams"][team]["score"] + (points if desired else -points))
                        entry["correct"] = desired
                        entry["overridden"] = True
                else:
                    order = payload.get("questionOrder")
                    names = payload.get("teamNames")
                    if not isinstance(order, list) or not order or not isinstance(names, list) or not max(2, len(room["teams"])) <= len(names) <= MAX_TEAMS:
                        return self.send_json({"error": "Invalid settings"}, 400)
                    room["teams"] += [{"name": f"Team {i + 1}", "score": 0, "players": []} for i in range(len(room["teams"]), len(names))]
                    for index, team in enumerate(room["teams"]):
                        team["score"] = 0
                        team["name"] = str(names[index])[:24] or team["name"]
                    room.update(stage="lobby", name=str(payload.get("name") or room.get("name"))[:36], questionOrder=order, gameLength=len(order),
                                qIndex=0, questionPhase="tossup", bonusQuestionIndex=None, bonusTeam=None, bonusComplete=False,
                                lockedTeams=[], lastResult=None, log=[], revealedWords=0, readComplete=False, buzzLocked=False,
                                shownAnswer=False, answerVisible=False, questionNonce=room.get("questionNonce", 0) + 1)
                bump_revision(room)
                return self.send_json({"ok": True, "room": room})
        room = payload
        if not isinstance(room, dict) or room.get("code") != code:
            return self.send_json({"error": "Invalid room"}, 400)
        with ROOM_LOCK:
            previous = ROOMS.get(code)
            incoming_keys = room.pop("questionKeys", None)
            incoming_bonus_keys = room.pop("bonusQuestionKeys", None)
            if incoming_keys is not None and (previous is None or room.get("stage") == "lobby"):
                ANSWER_KEYS[code] = incoming_keys
            if incoming_bonus_keys is not None and (previous is None or room.get("stage") == "lobby"):
                BONUS_KEYS[code] = incoming_bonus_keys
            if previous and previous.get("stage") == "summary":
                # Late snapshots from the finished game must not reopen it.
                return self.send_json({"ok": True, "stale": True})
            if previous:
                room["readWpm"] = previous.get("readWpm", 150)
                room["log"] = [] if previous.get("stage") == "lobby" else previous.get("log", [])
                if previous.get("stage") == "game" and room.get("stage") == "game" and room.get("qIndex", 0) < previous.get("qIndex", 0):
                    return self.send_json({"ok": True, "stale": True})
                # Roster and scores are changed only by their atomic API actions. Never let a stale
                # lobby/game snapshot erase players who joined moments before a state transition.
                room["teams"] = previous.get("teams", room.get("teams"))
                same_round = previous.get("stage") == "game" and room.get("stage") == "game" and previous.get("qIndex") == room.get("qIndex")
                same_phase = same_round and previous.get("questionPhase", "tossup") == room.get("questionPhase", "tossup")
                if same_phase:
                    # Reveal snapshots cannot roll back buzzes, answers, scores, or lockouts.
                    room["lockedTeams"] = previous.get("lockedTeams", room.get("lockedTeams", []))
                    room["lastResult"] = previous.get("lastResult")
                    room["buzzedTeam"] = previous.get("buzzedTeam")
                    room["buzzedBy"] = previous.get("buzzedBy")
                    room["buzzedPlayer"] = previous.get("buzzedPlayer")
                    old_session = previous.get("readSession", 0)
                    new_session = room.get("readSession", 0)
                    if old_session > new_session:
                        room["readSession"] = old_session
                        room["reading"] = previous.get("reading", False)
                        room["revealedWords"] = previous.get("revealedWords", 0)
                    elif old_session == new_session:
                        if not previous.get("reading", False):
                            room["reading"] = False
                            room["revealedWords"] = previous.get("revealedWords", 0)
                        elif room.get("reading", False):
                            room["revealedWords"] = max(previous.get("revealedWords", 0), room.get("revealedWords", 0))
                if same_phase:
                    if previous.get("readComplete"):
                        room["readComplete"] = True
                        room["buzzDeadline"] = previous.get("buzzDeadline")
                        room["buzzLocked"] = previous.get("buzzLocked", False)
                        room["answerDeadline"] = previous.get("answerDeadline")
                        room["answerSeconds"] = previous.get("answerSeconds")
                    elif room.get("readComplete"):
                        if room.get("questionPhase") == "bonus":
                            room["buzzDeadline"] = None
                            room["buzzLocked"] = False
                            room["answerSeconds"] = 20
                            room["answerDeadline"] = time.time() + 20
                            room["bonusComplete"] = False
                        else:
                            room["buzzDeadline"] = time.time() + 5
                            room["buzzLocked"] = False
                            room["answerDeadline"] = previous.get("answerDeadline")
                            room["answerSeconds"] = previous.get("answerSeconds")
                    else:
                        room["answerDeadline"] = previous.get("answerDeadline")
                        room["answerSeconds"] = previous.get("answerSeconds")
                room["revision"] = max(int(previous.get("revision", 0)), int(room.get("revision", 0)))
            bump_revision(room)
            ROOMS[code] = room
        return self.send_json({"ok": True})

    def do_DELETE(self):
        path = urlparse(self.path).path
        if path.startswith("/api/rooms/"):
            code = path.rsplit("/", 1)[-1].upper()
            ROOMS.pop(code, None)
            return self.send_json({"ok": True})
        return self.send_json({"error": "Not found"}, 404)


def lan_ip():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 80))
        return sock.getsockname()[0]
    except OSError:
        return "<your-computer-LAN-IP>"
    finally:
        sock.close()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print("Signal Science Bowl practice is running.")
    print(f"On this computer: http://localhost:{port}")
    print(f"On the same Wi-Fi: http://{lan_ip()}:{port}")
    print("Keep this window open while people are playing. Press Control+C to stop.")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
