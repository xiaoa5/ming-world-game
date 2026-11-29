import { spawnSync } from "node:child_process";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createChatGPT, ChatGPTError } from "../../artifacts/chatgpt-devkit/packages/local/dist/index.js";

const dpapi = fileURLToPath(new URL("./dpapi.ps1", import.meta.url));
const windows = process.platform === "win32" && Boolean(process.env.LOCALAPPDATA) && Boolean(process.env.SystemRoot);

function protect(operation, input) {
  const result = spawnSync(join(process.env.SystemRoot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"), [
    "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned",
    "-File", dpapi, operation,
  ], { input: Buffer.from(input).toString("base64"), timeout: 8000, maxBuffer: 4 * 1024 * 1024, windowsHide: true });
  if (result.error || result.status !== 0) {
    throw new ChatGPTError("credential_encryption_unavailable", "Windows could not protect this connection.");
  }
  return Buffer.from(result.stdout.toString("ascii"), "base64");
}

const encryption = {
  id: "ming-world-game-windows-dpapi-current-user-v1",
  isAvailable: () => windows,
  encrypt: (value) => protect("protect", value),
  decrypt: (value) => protect("unprotect", value).toString("utf8"),
};

async function operate() {
  if (!windows) throw new ChatGPTError("unsupported_platform", "Windows is required.");
  const directory = join(process.env.LOCALAPPDATA, "MingWorldGame", "chatgpt");
  const client = createChatGPT({
    appId: "ming-world-game",
    appName: "Ming World Game",
    redirectPort: 0,
    sendHostId: true,
    storageDir: directory,
    credentialEncryption: encryption,
  });
  const command = process.argv[2];
  if (command === "sign-in") {
    const session = await client.signIn({ reconsent: true, signal: AbortSignal.timeout(240_000) });
    return { sharing: session.sharing };
  }
  if (command === "models") {
    const session = await client.getSession();
    if (session.error) throw new ChatGPTError(session.error.code, "ChatGPT session unavailable.");
    const models = await client.listModels({ signal: AbortSignal.timeout(25_000) });
    return { models: models.slice(0, 100).map(({ slug }) => slug), profile: session.profileId };
  }
  if (command === "disconnect") {
    await client.disconnect();
    return {};
  }
  if (command === "check") {
    const sample = "明末 · connection check";
    if (encryption.decrypt(encryption.encrypt(sample)) !== sample) throw new Error("DPAPI round trip failed");
    // Check that the offline probe can run without opening or creating an account store.
    return { encryption: true };
  }
  if (command !== "respond") throw new Error("Unknown operation");

  let input = "";
  process.stdin.setEncoding("utf8");
  for await (const chunk of process.stdin) {
    if (input.length + chunk.length > 1_000_000) {
      throw new ChatGPTError("invalid_request", "The game context is too large.");
    }
    input += chunk;
  }
  const payload = JSON.parse(input);
  const session = await client.getSession();
  if (!session.sharing || payload.profile !== session.profileId) {
    throw new ChatGPTError("sign_in_required", "The selected game connection must be enabled again.");
  }
  const result = await client.streamResponse({
    model: payload.model,
    instructions: payload.instructions,
    input: payload.messages,
    signal: AbortSignal.timeout(165_000),
  });
  return { text: result.text.slice(0, 32_000) };
}

try {
  const result = await operate();
  process.stdout.write(JSON.stringify(result));
} catch (error) {
  const code = error instanceof ChatGPTError && /^[a-z0-9_]{1,80}$/.test(error.code)
    ? error.code : "bridge_error";
  process.stdout.write(JSON.stringify({ code }));
  process.exitCode = 1;
}
