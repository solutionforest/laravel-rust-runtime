<?php

return [
    // Longest edge of the generated thumbnail, in pixels.
    'max_dimension' => (int) env('RESIZE_MAX_DIMENSION', 320),

    // JPEG quality used for the thumbnail.
    'quality' => (int) env('RESIZE_QUALITY', 82),

    // Fixed sample JPEGs shipped inside the bundle (resources/samples).
    'samples' => [
        'landscape-1600x1200.jpg',
        'portrait-1200x1600.jpg',
        'wide-1920x1080.jpg',
        'square-1000x1000.jpg',
    ],
];
