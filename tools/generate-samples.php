<?php

/**
 * Generates the fixed JPEG resize samples committed under
 * demo-app/resources/samples. The output is deterministic (no randomness) so
 * every A/B run uses byte-identical inputs.
 *
 * Usage: php tools/generate-samples.php
 */

$outputDir = __DIR__.'/../demo-app/resources/samples';

if (! is_dir($outputDir) && ! mkdir($outputDir, 0o755, true) && ! is_dir($outputDir)) {
    fwrite(STDERR, "cannot create {$outputDir}\n");
    exit(1);
}

$samples = [
    'landscape-1600x1200.jpg' => [1600, 1200],
    'portrait-1200x1600.jpg' => [1200, 1600],
    'wide-1920x1080.jpg' => [1920, 1080],
    'square-1000x1000.jpg' => [1000, 1000],
];

foreach ($samples as $name => [$width, $height]) {
    $image = imagecreatetruecolor($width, $height);

    // Vertical gradient background.
    for ($y = 0; $y < $height; $y++) {
        $t = $y / max(1, $height - 1);
        $color = imagecolorallocate(
            $image,
            (int) (20 + 90 * $t),
            (int) (60 + 120 * (1 - $t)),
            (int) (140 + 80 * $t),
        );
        imageline($image, 0, $y, $width, $y, $color);
    }

    // Fixed grid of circles and diagonal lines for JPEG-friendly detail.
    for ($i = 0; $i < 12; $i++) {
        $radius = (int) (min($width, $height) * (0.03 + 0.01 * ($i % 5)));
        $cx = (int) (($width / 13) * ($i + 1));
        $cy = (int) ($height * (0.2 + 0.05 * ($i % 8)));
        $circleColor = imagecolorallocate($image, 250 - $i * 15, 210 - $i * 8, 80 + $i * 10);
        imagefilledellipse($image, $cx, $cy, $radius * 2, $radius * 2, $circleColor);
    }

    $lineColor = imagecolorallocate($image, 255, 255, 255);
    for ($i = 0; $i < 8; $i++) {
        $x = (int) (($width / 8) * $i);
        imageline($image, $x, 0, $width - $x, $height, $lineColor);
    }

    imagejpeg($image, $outputDir.'/'.$name, 92);
    imagedestroy($image);

    printf("wrote %s (%dx%d)\n", $name, $width, $height);
}
