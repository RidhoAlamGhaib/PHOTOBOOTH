<?php

namespace App\Http\Controllers;

use Illuminate\Http\Request;
use Illuminate\Support\Carbon;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;
use Symfony\Component\HttpFoundation\StreamedResponse;

/**
 * Coupon codes used on the booths, one row per code: when, which machine and outlet,
 * the layout and frame the customer picked, photos taken and sheets printed.
 * GET /dashboard/export-code-usage?period=daily|weekly|monthly|all&outlet=...  (CSV for Excel)
 */
class BoothUsageController extends Controller
{
    /**
     * @var array<string, string>
     */
    private const COLUMNS = [
        'used_at' => 'Dipakai',
        'code' => 'Kode',
        'order_id' => 'Order',
        'product' => 'Produk',
        'print_count' => 'Lembar (pesanan)',
        'used_outlet' => 'Outlet',
        'used_machine' => 'Mesin',
        'used_layout' => 'Layout',
        'used_frame' => 'Frame dipilih',
        'used_photos' => 'Foto diambil',
        'used_prints' => 'Lembar dicetak',
        'used_done_at' => 'Selesai',
        'used_folder_url' => 'Folder soft file',
    ];

    public function export(Request $request): StreamedResponse
    {
        $validated = $request->validate([
            'period' => ['sometimes', 'in:daily,weekly,monthly,all'],
            'outlet' => ['sometimes', 'nullable', 'string', 'max:60'],
        ]);
        $period = $validated['period'] ?? 'monthly';
        $outlet = trim((string) ($validated['outlet'] ?? ''));

        $cols = array_values(array_filter(
            ['used_at', 'used_machine', 'used_outlet', 'used_layout', 'used_frame', 'used_photos',
                'used_prints', 'used_done_at', 'used_folder_url'],
            fn (string $c) => Schema::hasColumn('order_items', $c)
        ));
        $query = DB::table('order_items')
            ->leftJoin('products', 'products.id', '=', 'order_items.product_id')
            ->whereNotNull('order_items.code')
            ->select(array_merge(
                ['order_items.code', 'order_items.order_id', 'order_items.printCount as print_count',
                    'products.name as product'],
                array_map(fn (string $c) => 'order_items.'.$c, $cols)
            ));
        if (in_array('used_at', $cols, true)) {
            $query->whereNotNull('order_items.used_at')->orderByDesc('order_items.used_at');
            if ($period !== 'all') {
                $now = Carbon::now('Asia/Jakarta');
                [$from, $to] = match ($period) {
                    'daily' => [$now->copy()->startOfDay(), $now->copy()->endOfDay()],
                    'weekly' => [$now->copy()->startOfWeek(), $now->copy()->endOfWeek()],
                    default => [$now->copy()->startOfMonth(), $now->copy()->endOfMonth()],
                };
                $query->whereBetween('order_items.used_at', [$from->format('Y-m-d H:i:s'), $to->format('Y-m-d H:i:s')]);
            }
        }
        if ($outlet !== '' && in_array('used_outlet', $cols, true)) {
            $query->where('order_items.used_outlet', 'like', '%'.$outlet.'%');
        }

        $name = 'pemakaian-kode-'.$period.'-'.Carbon::now('Asia/Jakarta')->format('Ymd-His').'.csv';

        return response()->streamDownload(function () use ($query) {
            $out = fopen('php://output', 'w');
            fwrite($out, "\xEF\xBB\xBF");                       // Excel reads UTF-8 with a BOM
            fputcsv($out, array_values(self::COLUMNS), ';');
            foreach ($query->cursor() as $row) {
                $line = [];
                foreach (array_keys(self::COLUMNS) as $key) {
                    $line[] = $row->{$key} ?? '';
                }
                fputcsv($out, $line, ';');
            }
            fclose($out);
        }, $name, ['Content-Type' => 'text/csv; charset=UTF-8']);
    }
}
