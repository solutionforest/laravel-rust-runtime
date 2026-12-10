<?php

/**
 * Fixed benchmark data: 200 posts, 5 approved comments each, 20 categories,
 * pretty permalinks. Run with: wp eval-file wordpress-seed.php --allow-root
 */

if (! defined('ABSPATH')) {
    fwrite(STDERR, "run this via wp eval-file\n");
    exit(1);
}

update_option('permalink_structure', '/%postname%/');

$categories = [];

for ($i = 1; $i <= 20; $i++) {
    $name = sprintf('Benchmark Category %02d', $i);
    $term = get_term_by('name', $name, 'category');

    if ($term) {
        $categories[] = (int) $term->term_id;
        continue;
    }

    $created = wp_insert_term($name, 'category');
    $categories[] = is_array($created) ? (int) ($created['term_id'] ?? 0) : 0;
}

$words = ['alpha', 'beta', 'gamma', 'delta', 'epsilon', 'zeta', 'eta', 'theta'];

for ($i = 1; $i <= 200; $i++) {
    $slug = sprintf('bench-post-%03d', $i);
    $existing = get_page_by_path($slug, OBJECT, 'post');

    if ($existing) {
        $postId = (int) $existing->ID;
    } else {
        $content = sprintf(
            'Benchmark post %03d with words %s %s. %s',
            $i,
            $words[$i % count($words)],
            $words[($i + 1) % count($words)],
            str_repeat('Lorem ipsum dolor sit amet, consectetur adipiscing elit. ', 12),
        );

        $postId = wp_insert_post([
            'post_title' => sprintf('Benchmark Post %03d', $i),
            'post_name' => $slug,
            'post_content' => $content,
            'post_status' => 'publish',
            'post_type' => 'post',
            'post_category' => [$categories[($i - 1) % 20]],
        ], true);

        if (is_wp_error($postId)) {
            fwrite(STDERR, "failed to create post {$i}: ".$postId->get_error_message()."\n");
            exit(1);
        }
    }

    $commentCount = (int) get_comments([
        'post_id' => $postId,
        'count' => true,
        'status' => 'approve',
    ]);

    for ($c = $commentCount; $c < 5; $c++) {
        wp_insert_comment([
            'comment_post_ID' => $postId,
            'comment_author' => 'Commenter '.($c + 1),
            'comment_author_email' => 'commenter'.($c + 1).'@example.test',
            'comment_content' => sprintf('Comment %d on post %03d mentions alpha and gamma.', $c + 1, $i),
            'comment_approved' => 1,
        ]);
    }
}

if (! get_user_by('login', 'admin')) {
    $userId = wp_create_user('admin', 'AdminPass123!', 'admin@example.test');
    if (! is_wp_error($userId)) {
        (new WP_User($userId))->set_role('administrator');
    }
}

echo "seeded 200 posts, 5 comments each, 20 categories\n";
