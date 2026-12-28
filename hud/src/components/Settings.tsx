import { useEffect, useState } from "react";
import { ipc } from "@ipc";
import type { CamiVoice, HostedUiInfo, Settings as S, SettingsInput, UpdateInfo } from "../types";

/** Settings form. Secrets cross IPC once, in save_settings, and are cleared
 *  from state right after; they are never read back, logged or stored in the webview. */
export function Settings({ initial, onSave, onClose }: { initial: S | null; onSave: (s: SettingsInput) => Promise<void>; onClose?: () => void }) {
  const [statusUrl, setStatusUrl] = useState(initial?.status_url ?? "");
  const [ntfyBase, setNtfyBase] = useState(initial?.ntfy_base ?? "https://ntfy.sh");
  const [topic, setTopic] = useState("");
  const [password, setPassword] = useState("");
  const [camiUrl, setCamiUrl] = useState(initial?.cami_api_url ?? "");
  const [camiPassword, setCamiPassword] = useState("");
  const [voice, setVoice] = useState<CamiVoice>(initial?.voice ?? "nova");
  const [muted, setMuted] = useState<boolean>(initial?.muted ?? false);
  const [wakeWord, setWakeWord] = useState<boolean>(initial?.wake_word ?? false);
  const [reduceMotion, setReduceMotion] = useState<boolean>(initial?.reduce_motion ?? false);
  const [msg, setMsg] = useState("");
  const [uiInfo, setUiInfo] = useState<HostedUiInfo | null>(null);
  const [updateMsg, setUpdateMsg] = useState("");
  const [updateAvail, setUpdateAvail] = useState<UpdateInfo | null>(null);

  useEffect(() => {
    void ipc.getHostedUiInfo().then(setUiInfo).catch(() => {});
  }, []);

  const save = async () => {
    const s: SettingsInput = {
      status_url: statusUrl.trim(),
      ntfy_base: ntfyBase.trim(),
      voice,
      muted,
      wake_word: wakeWord,
      reduce_motion: reduceMotion,
      cami_api_url: camiUrl.trim(),
    };
    if (topic) s.ntfy_topic = topic;
    if (password) s.password = password;
    if (camiPassword) s.cami_api_password = camiPassword;
    try {
      await onSave(s);
      setMsg("saved");
    } catch (e) {
      setMsg(`Error: ${String(e)}`);
    } finally {
      setTopic("");
      setPassword("");
      setCamiPassword("");
    }
  };

  const checkUpdates = async () => {
    setUpdateMsg("Checking…");
    try {
      const info = await ipc.checkUpdate();
      setUpdateAvail(info.available ? info : null);
      setUpdateMsg(info.available ? `Update v${info.version} available` : "Up to date");
    } catch (e) {
      setUpdateMsg(`Update check: ${String(e)}`);
    }
  };

  const installUpdate = async () => {
    setUpdateMsg("Installing update…");
    try {
      await ipc.installUpdate();
    } catch (e) {
      setUpdateMsg(`Install failed: ${String(e)}`);
    }
  };

  return (
    <div className="overlay">
      <form className="settings" data-testid="settings" aria-label="Settings" autoComplete="off"
        onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <h2>Cami Settings</h2>
        <label>Status URL<input data-testid="set-status-url" value={statusUrl} onChange={(e) => setStatusUrl(e.target.value)} placeholder="https://…/data/council/status.json" /></label>
        <label>ntfy base<input data-testid="set-ntfy-base" value={ntfyBase} onChange={(e) => setNtfyBase(e.target.value)} /></label>
        <label>ntfy topic<input type="password" data-testid="set-ntfy-topic" value={topic} onChange={(e) => setTopic(e.target.value)}
          placeholder={initial?.has_ntfy_topic ? "saved (type to replace)" : "not set"} /></label>
        <label>Password<input type="password" data-testid="set-password" value={password} onChange={(e) => setPassword(e.target.value)}
          placeholder={initial?.has_password ? "saved (type to replace)" : "not set"} /></label>
        <label>Cami address (box API)<input data-testid="set-cami-url" value={camiUrl} onChange={(e) => setCamiUrl(e.target.value)} placeholder="https://your-box.your-tailnet.ts.net" /></label>
        <label>Cami password<input type="password" data-testid="set-cami-password" value={camiPassword} onChange={(e) => setCamiPassword(e.target.value)}
          placeholder={initial?.has_cami_password ? "saved (type to replace)" : "not set"} /></label>
        <label>Cami voice (OpenAI TTS)
          <select data-testid="set-voice" value={voice} onChange={(e) => setVoice(e.target.value as CamiVoice)}>
            <option value="nova">Nova (warm, default)</option>
            <option value="shimmer">Shimmer (soft, bright)</option>
            <option value="coral">Coral (expressive, calm)</option>
          </select>
        </label>
        <div className="toggle-group">
          <label className="toggle-row">
            <input type="checkbox" data-testid="set-wake-word" checked={wakeWord} onChange={(e) => setWakeWord(e.target.checked)} />
            <span>Old wake word setting (unused: the mic button on the voice panel controls "Hey Cami")</span>
          </label>
          <label className="toggle-row">
            <input type="checkbox" data-testid="set-reduce-motion" checked={reduceMotion} onChange={(e) => setReduceMotion(e.target.checked)} />
            <span>Reduce motion (minimal animation &amp; glow)</span>
          </label>
          <label className="toggle-row">
            <input type="checkbox" data-testid="set-muted" checked={muted} onChange={(e) => setMuted(e.target.checked)} />
            <span>Mute Cami voice output</span>
          </label>
        </div>
        <div className="update-row">
          <span className="muted">
            UI: {uiInfo?.available ? `hosted (${uiInfo.version ?? "cached"})` : "bundled v0.5.0"}
          </span>
          <button type="button" className="btn btn-xs" data-testid="check-update" onClick={() => void checkUpdates()}>
            Check updates
          </button>
          {updateAvail?.available && (
            <button type="button" className="btn btn-xs btn-red" data-testid="install-update" onClick={() => void installUpdate()}>
              Install v{updateAvail.version}
            </button>
          )}
        </div>
        {updateMsg && <p className="result" data-testid="update-msg">{updateMsg}</p>}
        <div className="actions">
          <button type="submit" className="btn" data-testid="settings-save">Save</button>
          {onClose && <button type="button" className="btn" onClick={onClose} data-testid="settings-close">Close</button>}
        </div>
        {msg && <p className="result" data-testid="settings-msg">{msg}</p>}
      </form>
    </div>
  );
}
