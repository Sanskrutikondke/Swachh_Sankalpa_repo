document.addEventListener('DOMContentLoaded', function () {
    const toggle = document.getElementById('darkToggle');
    const root = document.documentElement;
    const saved = localStorage.getItem('sw_theme');

    // Restore saved theme
    if (saved === 'dark') {
        root.classList.add('dark');
        if (toggle) toggle.checked = true;
    }

    // Toggle dark/light mode
    if (toggle) {
        toggle.addEventListener('change', function () {
            if (this.checked) {
                root.classList.add('dark');
                localStorage.setItem('sw_theme', 'dark');
            } else {
                root.classList.remove('dark');
                localStorage.setItem('sw_theme', 'light');
            }
        });
    }

    // File preview (image or video)
    const media = document.querySelector('input[type=file][name=media]');
    if (media) {
        const preview = document.createElement('div');
        preview.style.marginTop = '10px';
        media.parentNode.insertBefore(preview, media.nextSibling);

        media.addEventListener('change', () => {
            preview.innerHTML = '';
            const f = media.files[0];
            if (!f) return;

            const url = URL.createObjectURL(f);

            if (f.type.startsWith('video/')) {
                const v = document.createElement('video');
                v.src = url;
                v.controls = true;
                v.style.maxWidth = '100%';
                preview.appendChild(v);
            } else {
                const img = document.createElement('img');
                img.src = url;
                img.style.maxWidth = '100%';
                img.style.borderRadius = '8px';
                preview.appendChild(img);
            }
        });
    }

    // Gallery search
    const search = document.getElementById('gallerySearch');
    if (search) {
        search.addEventListener('input', function () {
            const q = this.value.toLowerCase();
            document.querySelectorAll('.gallery-item').forEach(item => {
                item.style.display = item.innerText.toLowerCase().includes(q) ? '' : 'none';
            });
        });
    }

    // Confirm delete
    document.querySelectorAll('a.confirm-delete').forEach(a =>
        a.addEventListener('click', function (e) {
            if (!confirm('Delete?')) e.preventDefault();
        })
    );
});
