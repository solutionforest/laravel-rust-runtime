<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

class ResizeJob extends Model
{
    protected $keyType = 'string';

    public $incrementing = false;

    protected $fillable = [
        'id',
        'status',
        'sample',
        'source_width',
        'source_height',
        'source_bytes',
        'thumb_width',
        'thumb_height',
        'thumb_bytes',
        'resize_ms',
        'received_ms',
        'started_ms',
        'finished_ms',
        'received_at',
        'started_at',
        'finished_at',
        'error',
    ];

    protected $casts = [
        'source_width' => 'integer',
        'source_height' => 'integer',
        'source_bytes' => 'integer',
        'thumb_width' => 'integer',
        'thumb_height' => 'integer',
        'thumb_bytes' => 'integer',
        'resize_ms' => 'integer',
        'received_ms' => 'integer',
        'started_ms' => 'integer',
        'finished_ms' => 'integer',
        'received_at' => 'datetime',
        'started_at' => 'datetime',
        'finished_at' => 'datetime',
    ];
}
