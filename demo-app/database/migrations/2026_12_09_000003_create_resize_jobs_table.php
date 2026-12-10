<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('resize_jobs', function (Blueprint $table) {
            $table->uuid('id')->primary();
            $table->string('status')->default('queued'); // queued|processing|done|failed
            $table->string('sample');

            $table->unsignedInteger('source_width')->nullable();
            $table->unsignedInteger('source_height')->nullable();
            $table->unsignedInteger('source_bytes')->nullable();

            $table->unsignedInteger('thumb_width')->nullable();
            $table->unsignedInteger('thumb_height')->nullable();
            $table->unsignedInteger('thumb_bytes')->nullable();
            $table->unsignedInteger('resize_ms')->nullable();

            // Server-side millisecond timestamps for queue/end-to-end metrics.
            $table->unsignedBigInteger('received_ms')->nullable();
            $table->unsignedBigInteger('started_ms')->nullable();
            $table->unsignedBigInteger('finished_ms')->nullable();

            $table->dateTime('received_at', 6)->nullable();
            $table->dateTime('started_at', 6)->nullable();
            $table->dateTime('finished_at', 6)->nullable();

            $table->text('error')->nullable();
            $table->timestamps();

            $table->index('status');
            $table->index('received_at');
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('resize_jobs');
    }
};
