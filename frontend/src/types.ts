export interface CpuCluster {
  name: string;
  freq_mhz: number;
  max_mhz: number;
  load_pct: number;
  deep_idle_pct: number;
  sleep_state: string;
}

export interface TelemetryPoint {
  ts: number;
  cpu: number;
  ram: number;
  temp: number;
  soc: number | null;
  rx_kbps: number;
  tx_kbps: number;
}

export interface TelemetrySnapshot {
  timestamp: number;
  hostname: string;
  kernel: string;
  uptime_seconds: number;
  cpu: {
    percent: number;
    per_core: number[];
    clusters: CpuCluster[];
    load_avg: [number, number, number];
  };
  memory_disk: {
    ram_total_mb: number;
    ram_used_mb: number;
    ram_percent: number;
    swap_total_mb: number;
    swap_used_mb: number;
    swap_percent: number;
    disk_total_gb: number;
    disk_used_gb: number;
    disk_percent: number;
  };
  power: {
    battery: {
      soc_pct: number | null;
      status: string;
      voltage_v: number | null;
      current_ma: number | null;
      power_w: number | null;
      temp_c: number | null;
      cycle_count: number | null;
      charge_full_mah: number | null;
      charge_now_mah: number | null;
    };
    charger: {
      online: boolean;
      status: string;
      charge_behaviour: string;
      vbus_v: number | null;
      ibus_ma: number | null;
    };
    anti_swelling: {
      ENABLED: number;
      LOW_PCT: number;
      HIGH_PCT: number;
      DRAIN_ABOVE_PCT: number;
    };
  };
  thermals: Array<{ id: string; label: string; temp_c: number }>;
  network: Array<{
    name: string;
    up: boolean;
    ipv4: string;
    rx_kbps: number;
    tx_kbps: number;
    rx_mb: number;
    tx_mb: number;
    ssid?: string;
    signal_pct?: number | null;
  }>;
  hardware: {
    oled: {
      powered: boolean;
      phosh_active: boolean;
      rails: Record<string, string>;
    };
    venus_vpu_ready: boolean;
    haptics_ready: boolean;
    sensors_active: boolean;
    rtc_offset_saved: boolean;
    systemd_failed_count: number;
    systemd_failed_units: string[];
  };
  history: TelemetryPoint[];
}

export interface SimSlotInfo {
  slot: number;
  card_status: string;
  slot_status: string;
  logical_slot: number | null;
  iccid: string;
  msisdn?: string;
  protocol: string;
  is_euicc: boolean;
  eid: string;
  network?: {
    registration: string;
    cs_attached?: boolean;
    ps_attached?: boolean;
    mcc?: string;
    mnc?: string;
    operator?: string;
    rat?: string;
    rsrp_dbm?: number | null;
    rsrq_db?: number | null;
    snr_db?: number | null;
    error?: string;
  };
}

export interface SimCellularStatus {
  slots: SimSlotInfo[];
  active_at_slot: number;
  wwan: {
    connected: boolean;
    interface: string;
    ipv4: string;
    config: {
      autostart: boolean;
      slot: number;
      apn: string;
      metric: number;
    };
  };
}

export interface EsimChipInfo {
  slot: number;
  eid: string;
  default_smdp: string;
  root_smds: string;
  free_nvm_bytes: number | null;
  free_ram_bytes: number | null;
  installed_apps: number | null;
  sas_accreditation: string;
  profile_version: string;
  svn: string;
}

export interface EsimProfile {
  iccid: string;
  isdpAid?: string;
  profileState: string;
  profileNickname?: string;
  serviceProviderName?: string;
  profileName?: string;
  profileClass?: string;
}

export interface EsimNotification {
  seqNumber: number;
  profileManagementOperation: string;
  notificationAddress: string;
  iccid?: string;
}

export interface SmsMessage {
  id: number;
  direction: "in" | "out";
  slot: number;
  number: string;
  text: string;
  sms_timestamp: string;
  state: string;
  source: string;
  forwarded: number;
  created_at: number;
}

export interface ForwardRule {
  id: number;
  name: string;
  enabled: boolean;
  channel: string;
  config: Record<string, unknown>;
  filter_slot: number;
  filter_sender: string;
  filter_keyword: string;
  created_at: number;
}

export interface ForwardLog {
  id: number;
  sms_id: number | null;
  rule_id: number | null;
  rule_name: string;
  channel: string;
  status: string;
  detail: string;
  created_at: number;
}
