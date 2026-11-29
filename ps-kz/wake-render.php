<?php
// Пингует Render-сервис, чтобы он не засыпал (Render усыпляет free-сервис после 15 минут без запросов).
// Запускать через Plesk → Запланированные задачи каждые 10 минут.

$url = 'https://xiaozhi-robot.onrender.com/xiaozhi/ota/';

$ch = curl_init($url);
curl_setopt_array($ch, [
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_TIMEOUT        => 90,
    CURLOPT_FOLLOWLOCATION => true,
]);
curl_exec($ch);
$code = curl_getinfo($ch, CURLINFO_HTTP_CODE);
$err  = curl_error($ch);
curl_close($ch);

echo date('Y-m-d H:i:s') . " HTTP $code" . ($err ? " ERROR: $err" : '') . PHP_EOL;
