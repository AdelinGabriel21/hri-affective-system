import json
import math
import os
import time
from collections import deque
import paho.mqtt.client as mqtt
from dotenv import load_dotenv

load_dotenv()

BROKER_HOST = os.getenv("MQTT_HOST", "localhost")
BROKER_PORT = int(os.getenv("MQTT_PORT", 1883))

BASE_WEIGHTS_VALENCE = {"cv": 0.6, "eeg": 0.4}
BASE_WEIGHTS_AROUSAL = {"polar": 0.5, "cv": 0.3, "eeg": 0.2}

# 2D Russell Circumplex prototypes: (Valence, Arousal, spread sigma)
EMOTION_PROTOTYPES = {
    "stressed":       (-0.65,  0.75, 0.45),
    "unsure":         (-0.35,  0.20, 0.40),
    "calm_confident": ( 0.45, -0.25, 0.45),
    "joy":            ( 0.75,  0.55, 0.45),
    "neutral":        ( 0.00,  0.00, 0.35),
}

SENSOR_TIMEOUT_SEC = 3.0
EMA_ALPHA = 0.35
POST_INTERVENTION_DELAY_SEC = 12.0

session_ctx = {
    "session_id": "default",
    "phase": "interview",  # "baseline" | "interview" | "completed"
    "robot_speaking": False,
}

# Before-session baseline tracking
baseline_samples = {"cv_v": [], "cv_a": [], "polar_a": [], "eeg_v": [], "eeg_a": []}
baseline_stats = {}
baseline_affect = {"valence": 0.0, "arousal": 0.0, "stress": 0.25, "calibrated": False}

sensors = {
    "cv":    {"valence": 0.0, "arousal": 0.0, "confidence": 0.0, "last_seen": 0.0},
    "polar": {"arousal": 0.0, "confidence": 0.0, "last_seen": 0.0},
    "eeg":   {"valence": 0.0, "arousal": 0.0, "confidence": 0.0, "last_seen": 0.0},
}

ema_valence = 0.0
ema_arousal = 0.0
recent_states = deque(maxlen=3)
last_reaction_time = 0.0
pending_intervention_eval = None


def compute_stress_index(v, a):
    """Maps 2D (Valence, Arousal) to a normalized [0, 1] stress score."""
    raw = 0.6 * max(0.0, a) + 0.4 * max(0.0, -v)
    return round(max(0.0, min(1.0, raw)), 3)


def z_normalize(key, raw_val):
    """Normalizes against the 60s resting baseline if calibrated, squashed to [-1, 1]."""
    if key not in baseline_stats:
        return max(-1.0, min(1.0, raw_val))
    mean, std = baseline_stats[key]
    z = (raw_val - mean) / max(std, 0.15)
    return max(-1.0, min(1.0, math.tanh(z / 2.0)))


def finalize_baseline():
    """Computes resting z-score parameters and the 'BEFORE' fused baseline state."""
    global baseline_affect
    for k, vals in baseline_samples.items():
        if len(vals) >= 5:
            mean = sum(vals) / len(vals)
            var = sum((x - mean) ** 2 for x in vals) / len(vals)
            baseline_stats[k] = (mean, math.sqrt(var))

    # Compute fused resting state from baseline means
    b_cv_v = baseline_stats.get("cv_v", (0.0, 1.0))[0]
    b_eeg_v = baseline_stats.get("eeg_v", (0.0, 1.0))[0]
    b_polar_a = baseline_stats.get("polar_a", (0.0, 1.0))[0]
    b_cv_a = baseline_stats.get("cv_a", (0.0, 1.0))[0]
    b_eeg_a = baseline_stats.get("eeg_a", (0.0, 1.0))[0]

    base_v = round(0.6 * b_cv_v + 0.4 * b_eeg_v, 3)
    base_a = round(0.5 * b_polar_a + 0.3 * b_cv_a + 0.2 * b_eeg_a, 3)
    baseline_affect = {
        "valence": base_v,
        "arousal": base_a,
        "stress": compute_stress_index(base_v, base_a),
        "calibrated": True,
    }
    print(f"[FUSION] BEFORE-baseline finalized: {baseline_affect}")


def dynamic_weighted_average(values_dict, base_weights, now):
    num = 0.0
    den = 0.0
    for mod, b_w in base_weights.items():
        s = sensors[mod]
        if (now - s["last_seen"]) <= SENSOR_TIMEOUT_SEC and s["confidence"] > 0.05:
            eff_w = b_w * s["confidence"]
            num += eff_w * values_dict[mod]
            den += eff_w
    return (num / den) if den > 0 else 0.0


def apply_cross_modal_interaction(v, a, now):
    """
    Hybrid early+late interaction term: amplifies arousal when physiological arousal
    (Polar/EEG) and negative facial valence (CV) co-occur.
    """
    cv_active = (now - sensors["cv"]["last_seen"]) <= SENSOR_TIMEOUT_SEC
    phys_active = (
        (now - sensors["polar"]["last_seen"]) <= SENSOR_TIMEOUT_SEC
        or (now - sensors["eeg"]["last_seen"]) <= SENSOR_TIMEOUT_SEC
    )
    if cv_active and phys_active and v < -0.15 and a > 0.15:
        synergy = 0.25 * abs(v) * a
        a = min(1.0, a + synergy)
    return v, a


def classify_2d_circumplex(v, a):
    scores = {}
    for label, (pv, pa, sigma) in EMOTION_PROTOTYPES.items():
        dist_sq = (v - pv) ** 2 + (a - pa) ** 2
        scores[label] = math.exp(-dist_sq / (2.0 * sigma ** 2))
    total = sum(scores.values())
    probs = {k: round(val / total, 3) for k, val in scores.items()}
    best_state = max(probs, key=probs.get)
    return best_state, probs


def on_connect(client, userdata, flags, rc, properties=None):
    print(f"[FUSION] Connected ({rc}). Subscribing to telemetry & session control...")
    client.subscribe([("telemetry/#", 0), ("session/#", 1), ("robot/status", 1)])


def on_message(client, userdata, msg):
    global ema_valence, ema_arousal, last_reaction_time, pending_intervention_eval
    try:
        payload = json.loads(msg.payload.decode())
        topic = msg.topic
        now = time.time()

        # 1. Session & Robot Status Control
        if topic == "session/control":
            new_phase = payload.get("phase", session_ctx["phase"])
            if session_ctx["phase"] == "baseline" and new_phase == "interview":
                finalize_baseline()
            elif new_phase == "baseline":
                for k in baseline_samples:
                    baseline_samples[k].clear()
                baseline_stats.clear()
                baseline_affect["calibrated"] = False
            session_ctx["phase"] = new_phase
            session_ctx["session_id"] = payload.get("session_id", session_ctx["session_id"])
            return

        if topic == "robot/status":
            session_ctx["robot_speaking"] = bool(payload.get("speaking", False))
            return

        # 2. Sensor Ingestion
        if topic == "telemetry/cv":
            v = float(payload.get("valence", 0.0))
            a = float(payload.get("arousal", 0.0))
            c = float(payload.get("confidence", 0.9))
            if session_ctx["phase"] == "baseline":
                baseline_samples["cv_v"].append(v)
                baseline_samples["cv_a"].append(a)
            sensors["cv"].update({
                "valence": z_normalize("cv_v", v),
                "arousal": z_normalize("cv_a", a),
                "confidence": c,
                "last_seen": now,
            })

        elif topic == "telemetry/polar":
            a = float(payload.get("stress_index", 0.5)) * 2.0 - 1.0
            c = float(payload.get("confidence", 0.95))
            if session_ctx["phase"] == "baseline":
                baseline_samples["polar_a"].append(a)
            sensors["polar"].update({
                "arousal": z_normalize("polar_a", a),
                "confidence": c,
                "last_seen": now,
            })

        elif topic == "telemetry/eeg":
            v = max(-1.0, min(1.0, float(payload.get("faa", 0.0))))
            a = float(payload.get("stress_score", 0.5)) * 2.0 - 1.0
            c = float(payload.get("confidence", 0.85))
            if session_ctx["phase"] == "baseline":
                baseline_samples["eeg_v"].append(v)
                baseline_samples["eeg_a"].append(a)
            sensors["eeg"].update({
                "valence": z_normalize("eeg_v", v),
                "arousal": z_normalize("eeg_a", a),
                "confidence": c,
                "last_seen": now,
            })

        # 3. Hybrid Multimodal Fusion + EMA Smoothing
        raw_v = dynamic_weighted_average(
            {"cv": sensors["cv"]["valence"], "eeg": sensors["eeg"]["valence"]},
            BASE_WEIGHTS_VALENCE,
            now,
        )
        raw_a = dynamic_weighted_average(
            {"polar": sensors["polar"]["arousal"], "cv": sensors["cv"]["arousal"], "eeg": sensors["eeg"]["arousal"]},
            BASE_WEIGHTS_AROUSAL,
            now,
        )
        raw_v, raw_a = apply_cross_modal_interaction(raw_v, raw_a, now)

        ema_valence = EMA_ALPHA * raw_v + (1.0 - EMA_ALPHA) * ema_valence
        ema_arousal = EMA_ALPHA * raw_a + (1.0 - EMA_ALPHA) * ema_arousal

        mood, probs = classify_2d_circumplex(ema_valence, ema_arousal)
        recent_states.append(mood)

        live_stress = compute_stress_index(ema_valence, ema_arousal)
        stress_delta = round(live_stress - baseline_affect["stress"], 3)
        active_sensors = [m for m, s in sensors.items() if (now - s["last_seen"]) <= SENSOR_TIMEOUT_SEC]

        affect_packet = {
            "session_id": session_ctx["session_id"],
            "phase": session_ctx["phase"],
            "valence": round(ema_valence, 3),
            "arousal": round(ema_arousal, 3),
            "stress": live_stress,
            "baseline_stress": baseline_affect["stress"],
            "stress_delta": stress_delta,
            "calibrated": baseline_affect["calibrated"],
            "mood": mood,
            "probabilities": probs,
            "active_sensors": active_sensors,
            "timestamp": now,
        }
        print(f"[STATE] V={affect_packet['valence']:+.2f} A={affect_packet['arousal']:+.2f} | Stress={live_stress:.2f} (Δ{stress_delta:+.2f}) | Mood={mood} ({probs[mood]:.2f})")
        client.publish("affect/state", json.dumps(affect_packet), qos=0)

        # 4. AFTER-Intervention Recovery Check
        if pending_intervention_eval and now >= pending_intervention_eval["eval_at"]:
            eval_packet = {
                "session_id": session_ctx["session_id"],
                "action": pending_intervention_eval["action"],
                "stress_before": pending_intervention_eval["stress_before"],
                "stress_after": live_stress,
                "recovery_delta": round(pending_intervention_eval["stress_before"] - live_stress, 3),
                "timestamp": now,
            }
            print(f"[RECOVERY EVAL] Before: {eval_packet['stress_before']} -> After: {eval_packet['stress_after']}")
            client.publish("affect/intervention_eval", json.dumps(eval_packet), qos=1)
            pending_intervention_eval = None

        # 5. Adaptive Policy Gate (3 consecutive ticks + cooldown + interview phase)
        if (
            session_ctx["phase"] == "interview"
            and not session_ctx["robot_speaking"]
            and len(recent_states) == 3
            and len(set(recent_states)) == 1
            and mood != "neutral"
            and (now - last_reaction_time) >= 20.0
        ):
            last_reaction_time = now
            policy_map = {
                "stressed":       ("SOOTHE", "Take your time. Let's take a deep breath before we continue.", "open_arms"),
                "unsure":         ("ENCOURAGE", "You are doing fine. Let me rephrase that with a simpler angle.", "nod"),
                "calm_confident": ("CHALLENGE", "Great composure. Let's try a deeper technical follow-up question.", "lean_forward"),
                "joy":            ("AFFIRM", "I like your enthusiasm! Let's keep that momentum going.", "happy_gesture"),
            }
            action, speech, posture = policy_map[mood]
            cmd = {
                "session_id": session_ctx["session_id"],
                "action": action,
                "triggered_by": mood,
                "confidence": probs[mood],
                "stress_before": live_stress,
                "speech": speech,
                "posture": posture,
                "timestamp": now,
            }
            pending_intervention_eval = {
                "action": action,
                "stress_before": live_stress,
                "eval_at": now + POST_INTERVENTION_DELAY_SEC,
            }
            print(f"[DECISION] {mood} ({probs[mood]}) -> {action} (stress_before={live_stress})")
            client.publish("robot/command", json.dumps(cmd), qos=1)

    except Exception as e:
        print(f"[FUSION ERROR]: {e}")


def main():
    transport = "websockets" if BROKER_PORT == 443 else "tcp"
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"fusion-engine-local-{int(time.time())}",
        transport=transport,
    )
    if BROKER_PORT == 443:
        client.tls_set()
    client.on_connect = on_connect
    client.on_message = on_message
    print(f"[FUSION] Connecting to {BROKER_HOST}:{BROKER_PORT} ({transport})...")
    client.connect(BROKER_HOST, BROKER_PORT, 60)
    client.loop_forever()

if __name__ == "__main__":
    main()