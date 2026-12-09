<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

class JobEvent extends Model
{
    protected $fillable = [
        'name',
        'label',
        'status',
        'attempts',
        'message',
    ];

    protected $casts = [
        'attempts' => 'integer',
    ];
}
