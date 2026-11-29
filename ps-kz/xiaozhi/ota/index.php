<?php
/**
 * OTA-эндпоинт для прошивки xiaozhi-esp32 (протокол см. docs/ota.md проекта 78/xiaozhi-esp32).
 * Хранит состояние привязки устройств в plain-файле JSON рядом со скриптом — этого достаточно
 * для обычного shared-хостинга (ps.kz), где нет базы данных и постоянных процессов.
 *
 * Разместить этот файл так, чтобы он отвечал по адресу:
 *   https://ВАШ-ДОМЕН/xiaozhi/ota/            (POST — запрос конфигурации)
 *   https://ВАШ-ДОМЕН/xiaozhi/ota/activate    (POST — подтверждение привязки)
 * Рядом обязателен .htaccess из этой же папки (для второго пути).
 */

header('Content-Type: application/json; charset=utf-8');

// Публичный адрес голосового WebSocket-сервера (Render).
const WEBSOCKET_URL = 'wss://xiaozhi-robot2.onrender.com/xiaozhi/v1/';

const DEVICES_FILE = __DIR__ . '/devices.json';

function load_devices(): array {
    if (!file_exists(DEVICES_FILE)) {
        return [];
    }
    $data = json_decode((string) file_get_contents(DEVICES_FILE), true);
    return is_array($data) ? $data : [];
}

function save_devices(array $devices): void {
    // LOCK_EX — защита от гонок при параллельных запросах разных устройств.
    file_put_contents(DEVICES_FILE, json_encode($devices, JSON_PRETTY_PRINT | JSON_UNESCAPED_UNICODE), LOCK_EX);
}

function device_id_from_headers(): string {
    foreach ($_SERVER as $key => $value) {
        if (strtolower($key) === 'http_device_id' || strtolower($key) === 'device-id') {
            return (string) $value;
        }
    }
    // Некоторые SAPI кладут заголовок без преобразования дефисов.
    return (string) ($_SERVER['HTTP_DEVICE_ID'] ?? '');
}

$deviceId = device_id_from_headers();
if ($deviceId === '') {
    http_response_code(400);
    echo json_encode(['message' => 'Missing Device-Id header']);
    exit;
}

$devices = load_devices();
$device = $devices[$deviceId] ?? null;

$isActivateRequest = str_ends_with(rtrim($_SERVER['REQUEST_URI'] ?? '', '/'), '/activate');

if ($isActivateRequest) {
    // --- POST /xiaozhi/ota/activate ---
    if ($device === null || empty($device['pending'])) {
        http_response_code(202);
        echo json_encode(['message' => 'Device activation timeout']);
        exit;
    }

    $device['activated'] = true;
    $device['pending'] = false;
    $devices[$deviceId] = $device;
    save_devices($devices);

    echo json_encode([
        'message' => 'Device activated',
        'device_id' => $device['numeric_id'],
    ]);
    exit;
}

// --- POST /xiaozhi/ota/ (запрос конфигурации) ---
if ($device === null) {
    $device = [
        'activated' => false,
        'pending' => true,
        'code' => (string) random_int(100000, 999999),
        'challenge' => sprintf(
            '%04x%04x-%04x-%04x-%04x-%04x%04x%04x',
            random_int(0, 0xffff), random_int(0, 0xffff),
            random_int(0, 0xffff),
            random_int(0, 0xffff) | 0x4000,
            random_int(0, 0xffff) | 0x8000,
            random_int(0, 0xffff), random_int(0, 0xffff), random_int(0, 0xffff)
        ),
        'numeric_id' => count($devices) + 1,
    ];
    $devices[$deviceId] = $device;
    save_devices($devices);
}

$response = [
    'websocket' => [
        'url' => WEBSOCKET_URL,
    ],
    'server_time' => [
        'timestamp' => (int) (microtime(true) * 1000),
        'timezone_offset' => 300, // UTC+5 (Казахстан), в минутах
    ],
    'firmware' => [
        'version' => '1.0.0',
        'url' => '',
    ],
];

if (empty($device['activated'])) {
    $response['activation'] = [
        'code' => $device['code'],
        'message' => "xiaozhi\n" . $device['code'],
        'challenge' => $device['challenge'],
    ];
}

echo json_encode($response, JSON_UNESCAPED_SLASHES);
