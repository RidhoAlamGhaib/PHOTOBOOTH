<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    /**
     * Where and how a coupon code (order_items.code) was used on a booth.
     * used_at / used_machine may already exist (made by hand from migration_003_coupon_used.sql),
     * so every column is added only when missing.
     *
     * @var array<string, string>
     */
    private const COLUMNS = [
        'used_at' => 'timestamp',
        'used_machine' => 'string:60',
        'used_outlet' => 'string:60',
        'used_layout' => 'string:120',
        'used_frame' => 'string:120',
        'used_photos' => 'unsignedSmallInteger',
        'used_prints' => 'unsignedSmallInteger',
        'used_done_at' => 'timestamp',
        'used_folder_url' => 'string:255',
    ];

    public function up(): void
    {
        foreach (self::COLUMNS as $name => $type) {
            if (Schema::hasColumn('order_items', $name)) {
                continue;
            }
            Schema::table('order_items', function (Blueprint $table) use ($name, $type) {
                if (str_starts_with($type, 'string:')) {
                    $table->string($name, (int) substr($type, 7))->nullable();
                } else {
                    $table->{$type}($name)->nullable();
                }
            });
        }
        $hasIndex = collect(Schema::getIndexes('order_items'))
            ->contains(fn (array $index) => $index['columns'] === ['used_at']);
        if (! $hasIndex) {
            Schema::table('order_items', function (Blueprint $table) {
                $table->index('used_at');
            });
        }
    }

    /**
     * Reverse the migrations: only the columns this migration added (used_at / used_machine stay).
     */
    public function down(): void
    {
        foreach (array_keys(self::COLUMNS) as $name) {
            if (in_array($name, ['used_at', 'used_machine'], true) || ! Schema::hasColumn('order_items', $name)) {
                continue;
            }
            Schema::table('order_items', function (Blueprint $table) use ($name) {
                $table->dropColumn($name);
            });
        }
    }
};
