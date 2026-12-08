// Add the published Chrome Web Store URL here when available.
const STORE_URL = "";

const menu = document.querySelector("#menu");
const guide = document.querySelector("#setup");

const reduce = window.matchMedia(
  "(prefers-reduced-motion: reduce)"
);

let scroll;


/* =========================================
   MOBILE NAVIGATION
========================================= */

function closeMenu() {
  menu.setAttribute("aria-expanded", "false");
}

menu.onclick = () => {
  menu.setAttribute(
    "aria-expanded",
    String(menu.getAttribute("aria-expanded") !== "true")
  );
};

document.addEventListener("click", (event) => {
  if (!menu.contains(event.target)) {
    closeMenu();
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    closeMenu();
  }
});


/* =========================================
   ADD TO CHROME
========================================= */

for (const link of document.querySelectorAll(".install")) {

  if (STORE_URL) {
    link.href = STORE_URL;
    continue;
  }

  link.addEventListener("click", (event) => {

    event.preventDefault();

    scroll?.stop();

    guide.showModal();

  });

}

guide.querySelector(".close").onclick = () => {
  guide.close();
};

guide.onclose = () => {
  scroll?.start();
};

guide.onclick = (event) => {

  if (event.target !== guide) {
    return;
  }

  const bounds = guide.getBoundingClientRect();

  if (
    event.clientX < bounds.left ||
    event.clientX > bounds.right ||
    event.clientY < bounds.top ||
    event.clientY > bounds.bottom
  ) {
    guide.close();
  }

};


/* =========================================
   SMOOTH FAQ ACCORDION
========================================= */

for (const item of document.querySelectorAll(
  ".questions details"
)) {

  const summary = item.querySelector("summary");
  const answer = item.querySelector(".answer");
  const text = answer?.querySelector("p");

  const bar = summary.querySelector(
    ".toggle-icon span"
  );

  if (!answer || !text || !bar || !window.gsap) {
    continue;
  }

  let expanded = item.open;
  let tween;


  // Restore natural height after animation.

  function finish() {

    item.open = expanded;

    answer.inert = false;

    gsap.set(
      [answer, text, bar],
      {
        clearProps: "height,opacity,transform"
      }
    );

    tween = null;

    scroll?.resize();

  }


  summary.addEventListener("click", (event) => {

    event.preventDefault();

    // Allow rapid clicks to reverse the animation.

    expanded = tween
      ? !expanded
      : !item.open;

    tween?.kill();


    // Respect reduced-motion preferences.

    if (reduce.matches) {
      finish();
      return;
    }


    // Measure current height.

    const start = item.open
      ? answer.getBoundingClientRect().height
      : 0;


    // Prepare answer before opening.

    if (!item.open) {

      gsap.set(text, {
        y: -6,
        opacity: 0
      });

      gsap.set(bar, {
        scaleY: 1
      });

    }


    // Keep the details element open while sliding.

    item.open = true;

    answer.inert = !expanded;


    // Calculate actual answer height.

    const full = text.getBoundingClientRect().height;

    gsap.set(answer, {
      height: start
    });


    // Adjust duration for partially finished animations.

    const travel =
      Math.abs((expanded ? full : 0) - start) /
      Math.max(full, 1);

    const duration = Math.max(
      0.15,
      (expanded ? 0.5 : 0.43) * Math.sqrt(travel)
    );


    // Create GSAP timeline.

    tween = gsap.timeline({

      onComplete: finish,

      defaults: {
        ease: "power2.inOut"
      }

    });


    // Slide answer open or closed.

    tween.to(
      answer,
      {
        height: expanded ? full : 0,
        duration: duration
      },
      0
    );


    // Smooth text animation.

    tween.to(
      text,
      {
        opacity: expanded ? 1 : 0,

        y: expanded ? 0 : -6,

        duration: duration * 0.78,

        ease: "sine.inOut"
      },

      expanded ? duration * 0.16 : 0
    );


    // Animate plus to minus.

    tween.to(
      bar,
      {
        scaleY: expanded ? 0 : 1,

        duration: duration * 0.74,

        ease: "sine.inOut"
      },
      0
    );

  });


  // Handle resizing during an animation.

  const settle = () => {

    if (tween) {
      tween.kill();
      finish();
    }

  };

  reduce.addEventListener("change", settle);

  let width = item.clientWidth;

  if ("ResizeObserver" in window) {

    new ResizeObserver(() => {

      if (item.clientWidth !== width) {

        width = item.clientWidth;

        settle();

      }

    }).observe(item);

  }

}


/* =========================================
   PAPER PLANE ANIMATION
========================================= */

function heroFlight(tl) {

  const path = document.querySelector("#trail");

  const plane = document.querySelector(".plane");


  // Calculate SVG path length.

  const total = path.getTotalLength();

  const end = path.getPointAtLength(total);

  const takeoff = total * 0.782;

  const pen = {
    distance: 0
  };


  const originalEffect = path.getAttribute(
    "vector-effect"
  );

  path.removeAttribute("vector-effect");


  // Maintain consistent stroke thickness.

  const width = () => {

    const matrix = path.getScreenCTM();

    if (matrix && matrix.a && matrix.d) {

      path.style.strokeWidth = String(
        1.65 / Math.sqrt(
          Math.abs(matrix.a * matrix.d)
        )
      );

    }

  };

  width();

  window.addEventListener("resize", width);


  // Initial waveform state.

  gsap.set(path, {

    strokeDasharray: total + 1,

    strokeDashoffset: total + 1

  });


  // Initial plane state.

  gsap.set(plane, {

    opacity: 0,

    svgOrigin: "1030 86"

  });


  // Optimized setters for smooth movement.

  const setX = gsap.quickSetter(
    plane,
    "x",
    "px"
  );

  const setY = gsap.quickSetter(
    plane,
    "y",
    "px"
  );

  const turn = gsap.quickSetter(
    plane,
    "rotation",
    "deg"
  );


  // Calculate the plane position on the curve.

  function position() {

    const point = path.getPointAtLength(
      pen.distance
    );

    const progress =
      (pen.distance - takeoff) /
      (total - takeoff);

    setX(point.x - end.x);

    setY(point.y - end.y);

    turn(19 * (1 - progress));

  }


  // Draw the line as the plane moves.

  const draw = () => {

    path.style.strokeDashoffset = String(
      total - pen.distance
    );

  };


  /* Animation speed settings */

  const drawTime = 2.55;

  const glideTime = 2.65;

  const launch = 0.28 + drawTime;


  // Draw the waveform.

  tl.to(
    pen,
    {

      distance: takeoff,

      duration: drawTime,

      ease: "sine.inOut",

      onUpdate: draw

    },
    0.28
  );


  // Gradually reveal the paper plane.

  tl.to(
    plane,
    {

      opacity: 1,

      duration: 0.54,

      ease: "sine.inOut"

    },
    launch
  );


  // Fly the plane along the curve.

  tl.to(
    pen,
    {

      distance: total,

      duration: glideTime,

      ease: "sine.inOut",

      onUpdate: () => {

        draw();

        position();

      },

      onComplete: () => {

        path.style.strokeDasharray = "none";

      }

    },

    launch
  );


  // Gentle floating animation.

  tl.to(
    plane,
    {

      y: -4,

      rotation: 1.5,

      duration: 4.4,

      repeat: -1,

      yoyo: true,

      ease: "sine.inOut"

    },

    launch + glideTime
  );


  // Cleanup when motion preferences change.

  return () => {

    window.removeEventListener(
      "resize",
      width
    );

    gsap.set(plane, {
      clearProps: "transform,opacity"
    });

    plane.removeAttribute("transform");

    plane.removeAttribute("data-svg-origin");

    if (originalEffect) {

      path.setAttribute(
        "vector-effect",
        originalEffect
      );

    }

    path.style.removeProperty("stroke-width");

    path.style.removeProperty("stroke-dasharray");

    path.style.removeProperty("stroke-dashoffset");

  };

}


/* =========================================
   LENIS AND GSAP INITIALIZATION
========================================= */

if (
  window.gsap &&
  window.ScrollTrigger &&
  window.Lenis
) {

  gsap.registerPlugin(ScrollTrigger);


  gsap.matchMedia().add(

    "(prefers-reduced-motion: no-preference)",

    () => {


      /* =====================================
         LENIS SMOOTH SCROLL
      ===================================== */

      scroll = new Lenis({

        lerp: 0.11,

        smoothWheel: true,

        syncTouch: false,

        anchors: true

      });


      scroll.on(
        "scroll",
        ScrollTrigger.update
      );


      const tick = (time) => {

        scroll?.raf(time * 1000);

      };

      gsap.ticker.add(tick);


      /* =====================================
         HERO ENTRANCE ANIMATION
      ===================================== */

      const tl = gsap.timeline({

        defaults: {

          ease: "power3.out"

        }

      });


      // Animate the heading and button.

      tl.from(".intro > *", {

        y: 18,

        opacity: 0,

        stagger: 0.075,

        duration: 0.66,

        clearProps: "opacity,transform"

      });


      // Left-side photos.

      tl.from(
        ".photos",
        {

          x: -32,

          rotation: -6,

          opacity: 0,

          duration: 0.85

        },

        0.12
      );


      // Right-side notes.

      tl.from(
        ".note",
        {

          x: 32,

          rotation: 6,

          opacity: 0,

          duration: 0.85

        },

        0.12
      );


      // Start the paper plane animation.

      const cleanupFlight = heroFlight(tl);


      /* =====================================
         HOW IT WORKS ANIMATION
      ===================================== */

      gsap.from(".steps li", {

        scrollTrigger: {

          trigger: ".steps li",

          start: "top 94%",

          once: true

        },

        opacity: 0,

        y: 20,

        duration: 0.6,

        stagger: 0.11,

        clearProps: "opacity,transform"

      });


      /* =====================================
         FOLDER SCROLL ANIMATION
      ===================================== */

      gsap.from(".story figure img", {

        rotation: -5,

        y: 44,

        scrollTrigger: {

          trigger: ".story",

          start: "top 92%",

          end: "center 50%",

          scrub: 0.7

        }

      });


      /* =====================================
         FAQ PAPER PLANE ANIMATION
      ===================================== */

      gsap.from(".faq-flight image", {

        x: -32,

        y: 17,

        ease: "sine.inOut",

        scrollTrigger: {

          trigger: ".faq",

          start: "top 88%",

          end: "center 58%",

          scrub: 1.8

        }

      });


      /* =====================================
         CLEANUP
      ===================================== */

      return () => {

        cleanupFlight();

        gsap.ticker.remove(tick);

        scroll?.destroy();

        scroll = null;

      };

    }

  );

}