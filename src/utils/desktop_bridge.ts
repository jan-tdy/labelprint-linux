import {
  ConnectEvent,
  ConnectResult,
  DisconnectEvent,
  NiimbotAbstractClient,
  RawPacketSentEvent,
  Utils,
  instantiateClient,
  type ConnectionInfo,
  type NiimbotClientType,
} from "@mmote/niimbluelib";
import type { ConnectionType } from "$/types";

/*
 * Bridge to the Linux desktop shell (PyQt6 + QtWebEngine, see `niimblue_linux/`).
 *
 * The shell injects `window.__niimblueBridgeReady` (a promise of the Qt WebChannel object `bridge`)
 * before the page scripts run. In a regular browser it does not exist and everything here is a no-op.
 *
 * Contract (v1):
 *   bridge.call(reqId, method, argsJson)      -> result comes back through the `response` signal
 *   bridge.info(cb)                           -> cb(json) = { app, version, transports: { ble, serial } }
 *   signals: response(reqId, ok, payloadJson), rx(base64), disconnected(reason)
 *   methods: ble.connect, serial.connect, transport.write, transport.disconnect
 */

interface QtSignal<A extends unknown[]> {
  connect(callback: (...args: A) => void): void;
  disconnect(callback: (...args: A) => void): void;
}

interface QtBridge {
  call(reqId: string, method: string, argsJson: string): void;
  info(callback: (json: string) => void): void;
  response: QtSignal<[string, boolean, string]>;
  rx: QtSignal<[string]>;
  disconnected: QtSignal<[string]>;
}

declare global {
  interface Window {
    __niimblueBridgeReady?: Promise<QtBridge>;
  }
}

export type DesktopTransportKind = "ble" | "serial";

export interface DesktopInfo {
  app: string;
  version: string;
  transports: { ble: boolean; serial: boolean };
}

export interface TransportSupport {
  webBluetooth: boolean;
  webSerial: boolean;
  desktopBle: boolean;
  desktopSerial: boolean;
}

export class DesktopBridgeError extends Error {
  constructor(
    message: string,
    readonly code: string,
  ) {
    super(message);
    this.name = "DesktopBridgeError";
  }

  get cancelled(): boolean {
    return this.code === "cancelled";
  }
}

/** True when the page runs inside the Linux desktop shell. Safe to call before the bridge is ready. */
export const isDesktopShell = (): boolean =>
  typeof window !== "undefined" && window.__niimblueBridgeReady !== undefined;

export const bytesToBase64 = (data: Uint8Array): string => {
  let binary = "";
  const step = 0x8000;
  for (let i = 0; i < data.length; i += step) {
    binary += String.fromCharCode(...data.subarray(i, i + step));
  }
  return btoa(binary);
};

export const base64ToBytes = (b64: string): Uint8Array => {
  const binary = atob(b64);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    out[i] = binary.charCodeAt(i);
  }
  return out;
};

const BRIDGE_TIMEOUT_MS = 10_000;

const withTimeout = <T>(promise: Promise<T>, ms: number, message: string): Promise<T> =>
  new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(message)), ms);
    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (error) => {
        clearTimeout(timer);
        reject(error);
      },
    );
  });

type Pending = { resolve: (value: unknown) => void; reject: (reason: Error) => void };

export class DesktopBridge {
  private static instance?: Promise<DesktopBridge | undefined>;

  private readonly pending = new Map<string, Pending>();
  private readonly rxListeners = new Set<(data: Uint8Array) => void>();
  private readonly disconnectListeners = new Set<(reason: string) => void>();
  private counter = 0;

  private constructor(
    private readonly bridge: QtBridge,
    readonly info: DesktopInfo,
  ) {
    bridge.response.connect((reqId, ok, payload) => this.onResponse(reqId, ok, payload));
    bridge.rx.connect((b64) => {
      const data = base64ToBytes(b64);
      this.rxListeners.forEach((cb) => cb(data));
    });
    bridge.disconnected.connect((reason) => this.disconnectListeners.forEach((cb) => cb(reason)));
  }

  /** Resolves to the bridge, or `undefined` when not running inside the desktop shell. */
  static get(): Promise<DesktopBridge | undefined> {
    if (!isDesktopShell()) {
      return Promise.resolve(undefined);
    }

    this.instance ??= (async () => {
      const bridge = await withTimeout(
        window.__niimblueBridgeReady!,
        BRIDGE_TIMEOUT_MS,
        "Desktop bridge did not become ready",
      );
      const info = await new Promise<DesktopInfo>((resolve, reject) => {
        try {
          bridge.info((json) => resolve(JSON.parse(json) as DesktopInfo));
        } catch (e) {
          reject(e);
        }
      });
      return new DesktopBridge(bridge, info);
    })().catch((e) => {
      console.error("Desktop bridge init failed", e);
      this.instance = undefined;
      return undefined;
    });

    return this.instance;
  }

  request<T = Record<string, unknown>>(method: string, args: object = {}): Promise<T> {
    const reqId = `r${++this.counter}`;

    return new Promise<T>((resolve, reject) => {
      this.pending.set(reqId, { resolve: resolve as (value: unknown) => void, reject });
      try {
        this.bridge.call(reqId, method, JSON.stringify(args));
      } catch (e) {
        this.pending.delete(reqId);
        reject(e instanceof Error ? e : new Error(String(e)));
      }
    });
  }

  onRx(cb: (data: Uint8Array) => void): () => void {
    this.rxListeners.add(cb);
    return () => this.rxListeners.delete(cb);
  }

  onDisconnected(cb: (reason: string) => void): () => void {
    this.disconnectListeners.add(cb);
    return () => this.disconnectListeners.delete(cb);
  }

  private onResponse(reqId: string, ok: boolean, payload: string) {
    const pending = this.pending.get(reqId);
    if (pending === undefined) {
      return;
    }
    this.pending.delete(reqId);

    let parsed: unknown;
    try {
      parsed = payload ? JSON.parse(payload) : {};
    } catch {
      parsed = { message: payload };
    }

    if (ok) {
      pending.resolve(parsed);
    } else {
      const err = (parsed ?? {}) as { message?: string; code?: string };
      pending.reject(new DesktopBridgeError(err.message ?? "Desktop bridge error", err.code ?? "error"));
    }
  }
}

export interface DesktopConnectOptions {
  /** BLE: connect straight to this address (skips the chooser). */
  address?: string;
  /** Serial: open this device path (skips the chooser), e.g. `/dev/ttyACM0`. */
  path?: string;
}

/**
 * Printer client that talks through the desktop shell instead of Web Bluetooth / Web Serial.
 * The shell (Python: bleak / pyserial) owns the link; this class only moves raw bytes.
 */
export class NiimbotDesktopClient extends NiimbotAbstractClient {
  private bridge?: DesktopBridge;
  private connected = false;
  private unsubscribers: Array<() => void> = [];

  constructor(private readonly kind: DesktopTransportKind) {
    super();
  }

  async connect(options?: DesktopConnectOptions): Promise<ConnectionInfo> {
    await this.disconnect();

    const bridge = await DesktopBridge.get();
    if (bridge === undefined) {
      throw new Error("Desktop bridge is not available");
    }
    this.bridge = bridge;

    // Subscribe before connecting so the very first packets are not lost.
    this.unsubscribers = [
      bridge.onRx((data) => this.processRawPacket(data)),
      bridge.onDisconnected(() => this.onLinkLost()),
    ];

    let name: string | undefined;
    try {
      const result = await bridge.request<{ name?: string }>(`${this.kind}.connect`, options ?? {});
      name = result.name;
    } catch (e) {
      this.unsubscribe();
      throw e;
    }

    this.connected = true;

    await this.negotiateAndGetPrinterInfo(() => void this.disconnect());

    const info: ConnectionInfo = {
      deviceName: name,
      result: this.printerInfo.connectResult ?? ConnectResult.FirmwareErrors,
    };

    this.emit("connect", new ConnectEvent(info));
    return info;
  }

  async disconnect(): Promise<void> {
    this.stopHeartbeat();

    const wasConnected = this.connected;
    this.connected = false;
    this.unsubscribe();

    if (wasConnected && this.bridge !== undefined) {
      try {
        await this.bridge.request("transport.disconnect");
      } catch (e) {
        console.warn("transport.disconnect failed", e);
      }
      this.emit("disconnect", new DisconnectEvent());
    }
  }

  isConnected(): boolean {
    return this.connected;
  }

  async sendRaw(data: Uint8Array, force?: boolean): Promise<void> {
    const send = async () => {
      if (!this.connected || this.bridge === undefined) {
        throw new Error("Channel is closed");
      }
      await Utils.sleep(this.packetIntervalMs);
      await this.bridge.request("transport.write", { data: bytesToBase64(data) });
      this.emit("rawpacketsent", new RawPacketSentEvent(data));
    };

    if (force) {
      await send();
    } else {
      await this.mutex.runExclusive(send);
    }
  }

  getType(): NiimbotClientType {
    // The library's union does not know our transports, but nothing inside it switches on this value.
    return (this.kind === "ble" ? "desktop-ble" : "desktop-serial") as unknown as NiimbotClientType;
  }

  private onLinkLost() {
    if (!this.connected) {
      return;
    }
    this.connected = false;
    this.stopHeartbeat();
    this.unsubscribe();
    this.emit("disconnect", new DisconnectEvent());
  }

  private unsubscribe() {
    this.unsubscribers.forEach((off) => off());
    this.unsubscribers = [];
  }
}

/** Create a printer client for the given connection type. */
export const createPrinterClient = (type: ConnectionType): NiimbotAbstractClient => {
  if (type === "desktop-ble") {
    return new NiimbotDesktopClient("ble");
  }
  if (type === "desktop-serial") {
    return new NiimbotDesktopClient("serial");
  }
  return instantiateClient(type);
};

/** Which transports can be used right now. Inside the desktop shell only the shell's transports are offered. */
export const detectTransports = async (): Promise<TransportSupport> => {
  const bridge = await DesktopBridge.get();

  if (bridge !== undefined) {
    return {
      webBluetooth: false,
      webSerial: false,
      desktopBle: bridge.info.transports.ble,
      desktopSerial: bridge.info.transports.serial,
    };
  }

  const web = Utils.getAvailableTransports();
  return { webBluetooth: web.webBluetooth, webSerial: web.webSerial, desktopBle: false, desktopSerial: false };
};
