<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

class Heartbeat extends Model
{
    protected $fillable = [
        'id',
        'count',
        'last_ran_at',
    ];

    protected $casts = [
        'count' => 'integer',
        'last_ran_at' => 'datetime',
    ];
}
