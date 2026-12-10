<?php

namespace App\Http\Controllers;

use App\Models\User;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Auth;
use Illuminate\Support\Facades\Cookie;
use Illuminate\Support\Facades\Hash;
use RuntimeException;

/**
 * Request-isolation test endpoints. Registered only outside production (see
 * routes/web.php) and used by smoke_test.py to verify that a warm PHP worker
 * does not leak auth, session, locale, cookie or upload state between requests.
 */
class TestController extends Controller
{
    public function login(string $user)
    {
        $account = User::query()->firstOrCreate(
            ['email' => $user.'@example.test'],
            ['name' => $user, 'password' => Hash::make('secret')],
        );

        Auth::guard('web')->login($account);

        return response()->json(['user' => $account->email, 'id' => $account->id]);
    }

    public function me()
    {
        $user = Auth::guard('web')->user();

        return response()->json([
            'user' => $user?->email,
            'id' => $user?->id,
            'guest' => $user === null,
        ]);
    }

    public function setLocale(string $locale)
    {
        app()->setLocale($locale);

        return response()->json(['locale' => app()->getLocale()]);
    }

    public function locale()
    {
        return response()->json(['locale' => app()->getLocale()]);
    }

    public function boom(): never
    {
        throw new RuntimeException('test boom');
    }

    public function upload(Request $request)
    {
        $file = $request->file('file');

        if (! $file) {
            return response()->json(['error' => 'missing file'], 422);
        }

        return response()->json([
            'name' => $file->getClientOriginalName(),
            'size' => $file->getSize(),
            'sha256' => hash_file('sha256', $file->getRealPath()),
        ]);
    }

    public function form(Request $request)
    {
        return response()->json(['input' => $request->all()]);
    }

    public function cookies()
    {
        Cookie::queue('isolation_a', '1');
        Cookie::queue('isolation_b', '2');

        return response()->json(['ok' => true]);
    }

    public function requestInfo(Request $request)
    {
        return response()->json([
            'ip' => $request->ip(),
            'secure' => $request->isSecure(),
            'port' => $request->getPort(),
            'scheme' => $request->getScheme(),
        ]);
    }
}
